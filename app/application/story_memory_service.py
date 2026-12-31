"""14.8B 分层故事记忆服务：确定性摘要持久化、LLM 异步版本化替换与分层装配。"""

from __future__ import annotations

import copy
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.llm_usage_service import record_llm_usage
from app.config import settings
from app.domain.play_mode import room_play_mode
from app.domain.rag_log import redact_text
from app.domain.session_overlay import effective_run_sheet
from app.domain.story_foreshadow import foreshadow_context_summary
from app.domain.story_memory import (
    LEVEL_BIG,
    LEVEL_GLOBAL,
    LEVEL_SMALL,
    STORY_MEMORY_SCHEMA_VERSION,
    active_scope,
    derive_stage_plan,
    privacy_terms_for_room,
    render_big_stage_summary,
    render_global_summary,
    render_small_stage_summary,
    select_memory_layers,
    validate_llm_summary,
)
from app.infrastructure.db.models import Event, Room, RoomCharacter, StoryMemorySummary, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session, register_post_commit

_PUBLIC_SNIPPET_TYPES = (
    "narrative.completed",
    "npc.response",
    "clue.discovered",
)
_PUBLIC_VISIBILITIES = ("table", "public")
_CLAIM_LOCK = threading.Lock()
_CLAIMS: dict[str, float] = {}


class StoryMemoryEnhancer:
    """持久 AgentJob 语义摘要调度 API（P0-2）：不阻塞回合，失败回退确定性摘要。"""

    @staticmethod
    def _idempotency_key(
        room_id: int,
        level: str,
        stage_id: str,
        chain_id: str,
        branch_id: str,
        base_version: int,
    ) -> str:
        return (
            f"story_memory:{int(room_id)}:{level}:{stage_id}:"
            f"{chain_id or '-'}:{branch_id or '-'}:{int(base_version or 0)}"
        )[:128]

    @staticmethod
    def _map_status(status: str) -> str:
        return {
            "pending": "running",
            "processing": "running",
            "done": "done",
            "failed": "failed",
            "cancelled": "failed",
        }.get(str(status or ""), "none")

    @classmethod
    def schedule(
        cls,
        room_id: int,
        level: str,
        stage_id: str,
        *,
        chain_id: str = "",
        branch_id: str = "",
        base_version: int = 0,
    ) -> dict[str, Any]:
        from sqlalchemy import select

        from app.application.agent_job_service import enqueue
        from app.infrastructure.db.models import AgentJob, utcnow
        from app.infrastructure.db.session import db_session

        key = cls._idempotency_key(
            room_id, level, stage_id, chain_id, branch_id, base_version
        )
        payload = {
            "room_id": int(room_id),
            "level": str(level or ""),
            "stage_id": str(stage_id or ""),
            "chain_id": str(chain_id or ""),
            "branch_id": str(branch_id or ""),
            "base_version": int(base_version or 0),
        }
        with db_session() as session:
            existing = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == int(room_id),
                    AgentJob.kind == "story_memory_summary",
                    AgentJob.idempotency_key == key,
                )
            )
            if existing is not None:
                if str(existing.status or "") in {"pending", "processing", "done"}:
                    return {
                        "scheduled": False,
                        "status": cls._map_status(existing.status),
                        "job_id": int(existing.id),
                    }
                now = utcnow().replace(microsecond=0)
                existing.status = "pending"
                existing.attempts = 0
                existing.available_at = now
                existing.last_error = None
                existing.locked_by = None
                existing.locked_at = None
                existing.cancel_requested = False
                existing.payload_json = payload
                existing.updated_at = now
                job_id = int(existing.id)
            else:
                job = enqueue(
                    session,
                    int(room_id),
                    "story_memory_summary",
                    payload,
                    idempotency_key=key,
                )
                job_id = int(job.id)
        return {"scheduled": True, "status": "running", "job_id": job_id}

    @classmethod
    def _job_snapshot(
        cls,
        room_id: int,
        level: str,
        stage_id: str,
        chain_id: str,
        branch_id: str,
        base_version: int,
    ) -> dict[str, Any] | None:
        from app.application.agent_job_service import find_job
        from app.infrastructure.db.session import db_session

        key = cls._idempotency_key(
            room_id, level, stage_id, chain_id, branch_id, base_version
        )
        with db_session() as session:
            job = find_job(session, int(room_id), "story_memory_summary", key)
            if job is None:
                return None
            result = job.result_json if isinstance(job.result_json, dict) else None
            return {
                "job_id": int(job.id),
                "raw_status": str(job.status or ""),
                "status": cls._map_status(job.status),
                "result": result,
                "error": str(job.last_error or ""),
                "updated_at": job.updated_at,
            }

    @classmethod
    def wait(
        cls,
        room_id: int,
        level: str,
        stage_id: str,
        *,
        chain_id: str = "",
        branch_id: str = "",
        base_version: int = 0,
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        snapshot = cls._job_snapshot(
            room_id, level, stage_id, chain_id, branch_id, base_version
        )
        if snapshot is None:
            return None
        deadline = (
            time.perf_counter() + float(timeout)
            if timeout is not None
            else None
        )
        while snapshot is not None and snapshot["status"] == "running":
            if deadline is not None and time.perf_counter() >= deadline:
                break
            time.sleep(0.05)
            snapshot = cls._job_snapshot(
                room_id, level, stage_id, chain_id, branch_id, base_version
            )
        if snapshot is None:
            return None
        return {
            "status": snapshot["status"],
            "result": snapshot["result"],
            "error": snapshot["error"],
            "job_id": snapshot["job_id"],
            "elapsed_seconds": None,
        }

    @classmethod
    def status(
        cls,
        room_id: int,
        level: str,
        stage_id: str,
        *,
        chain_id: str = "",
        branch_id: str = "",
        base_version: int = 0,
    ) -> dict[str, Any]:
        return cls.wait(
            room_id,
            level,
            stage_id,
            chain_id=chain_id,
            branch_id=branch_id,
            base_version=base_version,
            timeout=0,
        ) or {"status": "none"}

    @classmethod
    def clear(cls, room_id: int | None = None) -> None:
        try:
            from app.application.agent_job_service import cancel_room_jobs

            if room_id is not None:
                cancel_room_jobs(int(room_id), kind="story_memory_summary")
        except Exception:  # noqa: BLE001
            pass


def _event_text(payload: dict[str, Any]) -> str:
    for key in ("text", "detail", "reply", "summary"):
        text = str(payload.get(key) or "").strip()
        if text:
            return text
    return ""


def collect_privacy_terms(
    session: Session, room: Any
) -> tuple[list[str], list[str]]:
    """收集房间秘密原文与不可见角色私有词，用于摘要/上下文脱敏。"""
    rows = list(
        session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all()
    )
    sheets = [(row.state_json or {}) for row in rows]
    injections = [str(getattr(row, "story_injection", "") or "") for row in rows]
    return privacy_terms_for_room(
        sheets,
        run_sheet=room.run_sheet_json or {},
        play_mode=room_play_mode(room),
        story_injections=injections,
    )


def _room_events(session: Session, room_id: int) -> list[Event]:
    return list(
        session.scalars(
            select(Event).where(Event.room_id == int(room_id)).order_by(Event.seq)
        ).all()
    )


def _node_boundaries(
    events: list[Event], plan: dict[str, Any]
) -> list[tuple[dict[str, Any], int, int]]:
    """按 node.resolved 事件切分小阶段事件区间 [(stage, start_seq, end_seq)]。"""
    resolution_seq: dict[str, int] = {}
    for event in events:
        if event.type != "node.resolved":
            continue
        payload = event.payload_json or {}
        node_id = str(payload.get("node_id") or "")
        if node_id and node_id not in resolution_seq:
            resolution_seq[node_id] = int(event.seq)
    latest_seq = int(events[-1].seq) if events else 0
    ranges: list[tuple[dict[str, Any], int, int]] = []
    cursor = 0
    stages = sorted(
        plan.get("small_stages") or [], key=lambda item: int(item.get("order") or 0)
    )
    for stage in stages:
        node_id = str(stage.get("node_id") or "")
        status = str(stage.get("status") or "")
        resolved_seq = resolution_seq.get(node_id)
        if status == "resolved" and resolved_seq is not None and resolved_seq >= cursor:
            end_seq = resolved_seq
        elif status == "current":
            end_seq = latest_seq
        else:
            end_seq = cursor
        ranges.append((stage, cursor, end_seq))
        if end_seq > cursor:
            cursor = end_seq
    return ranges


def _stage_evidence(
    session: Session,
    room: Any,
    state: dict[str, Any],
    run_sheet: dict[str, Any],
    plan: dict[str, Any],
    *,
    private_terms: list[str],
    hidden_terms: list[str],
) -> dict[str, dict[str, Any]]:
    events = _room_events(session, room.id)
    ranges = _node_boundaries(events, plan)
    clues_by_id = {
        str(item.get("id") or ""): item
        for item in (run_sheet.get("clues") or [])
        if isinstance(item, dict) and item.get("id")
    }
    discovered_ids = {
        str(item) for item in (state.get("clues") or []) if str(item).strip()
    }
    nodes_by_id = {
        str(node.get("id") or ""): node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    result: dict[str, dict[str, Any]] = {}
    for stage, start_seq, end_seq in ranges:
        node_id = str(stage.get("node_id") or "")
        node = nodes_by_id.get(node_id) or {}
        guidance = node.get("guidance") if isinstance(node.get("guidance"), dict) else {}
        objective = str(guidance.get("story") or guidance.get("standard") or "")
        snippets: list[dict[str, Any]] = []
        clue_ids: list[str] = []
        turn_ids: list[str] = []
        event_ids: list[int] = []
        for event in events:
            if event.seq <= start_seq or event.seq > end_seq:
                continue
            if event.type == "clue.discovered":
                payload = event.payload_json or {}
                clue_id = str(payload.get("clue_id") or payload.get("id") or "")
                if clue_id and clue_id in discovered_ids and clue_id not in clue_ids:
                    clue_ids.append(clue_id)
                continue
            if event.type not in _PUBLIC_SNIPPET_TYPES:
                continue
            if event.channel == "dm" or event.visibility not in _PUBLIC_VISIBILITIES:
                continue
            payload = event.payload_json or {}
            text = _event_text(payload)
            if not text:
                continue
            turn_id = str(payload.get("turn_id") or "")
            if turn_id:
                turn_ids.append(turn_id)
            event_ids.append(int(event.id))
            snippets.append(
                {
                    "text": text,
                    "event_id": int(event.id),
                    "seq": int(event.seq),
                    "turn_id": turn_id,
                }
            )
        for clue in (run_sheet.get("clues") or []):
            if not isinstance(clue, dict):
                continue
            clue_id = str(clue.get("id") or "")
            if (
                clue_id
                and clue_id in discovered_ids
                and str(clue.get("node_id") or "") == node_id
                and clue_id not in clue_ids
            ):
                clue_ids.append(clue_id)
        clue_items = [
            clues_by_id[clue_id]
            for clue_id in clue_ids
            if clue_id in clues_by_id
        ]
        result[str(stage.get("stage_id") or "")] = {
            "stage": stage,
            "objective": objective,
            "snippets": snippets[-4:],
            "clue_items": clue_items,
            "turn_ids": list(dict.fromkeys(turn_ids))[:10],
            "event_ids": event_ids[-20:],
        }
    return result


def _global_payload(
    room: Any,
    state: dict[str, Any],
    run_sheet: dict[str, Any],
    plan: dict[str, Any],
    *,
    private_terms: list[str],
    hidden_terms: list[str],
) -> dict[str, Any]:
    nodes = [
        node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    node_titles = {
        str(node.get("id") or ""): str(node.get("title") or node.get("id") or "")
        for node in nodes
    }
    resolved = list(state.get("resolved_nodes") or [])
    current_node_id = str(state.get("current_node_id") or "")
    current_node = next(
        (node for node in nodes if str(node.get("id") or "") == current_node_id),
        {},
    )
    guidance = (
        current_node.get("guidance")
        if isinstance(current_node.get("guidance"), dict)
        else {}
    )
    objective = (
        f"{current_node.get('title', '')}："
        f"{guidance.get('story') or guidance.get('standard') or ''}"
    ).strip("：")
    resolved_titles = [
        node_titles[str(node_id)]
        for node_id in resolved
        if str(node_id) in node_titles
    ]
    remaining_titles = [
        node_titles[str(node.get("id") or "")]
        for node in nodes
        if str(node.get("id") or "") not in set(str(item) for item in resolved)
        and node_titles.get(str(node.get("id") or ""))
    ]
    discovered_clues = [
        clue
        for clue in (run_sheet.get("clues") or [])
        if isinstance(clue, dict)
        and str(clue.get("id") or "") in set(str(item) for item in (state.get("clues") or []))
    ]
    known_conclusions = [
        {"id": item.get("id"), "text": item.get("text", "")}
        for item in (run_sheet.get("conclusions") or [])
        if isinstance(item, dict)
        and str(item.get("id") or "") in (state.get("conclusions") or {})
    ]
    open_foreshadowing = foreshadow_context_summary(run_sheet, state)
    relationships = [
        {
            "name": str(npc.get("name") or npc.get("id") or ""),
            "role": str(npc.get("role") or ""),
        }
        for npc in (run_sheet.get("npcs") or [])
        if isinstance(npc, dict) and str(npc.get("name") or npc.get("id") or "")
    ]
    ending_ids = [
        str(item.get("id") or "")
        for item in (run_sheet.get("endings") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    world_facts = [
        str(item.get("text") or "").strip()
        for item in (run_sheet.get("world_facts") or [])
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ]
    summary = render_global_summary(
        run_sheet=run_sheet,
        objective=objective,
        resolved_titles=resolved_titles,
        remaining_titles=remaining_titles,
        discovered_clues=discovered_clues,
        known_conclusions=known_conclusions,
        open_foreshadowing=open_foreshadowing,
        relationships=relationships,
        ending_ids=ending_ids,
        world_facts=world_facts,
        node_ids=list(dict.fromkeys([*resolved, current_node_id]))
        if current_node_id
        else resolved,
        scope=plan.get("scope") or active_scope(state),
        private_terms=private_terms,
        hidden_terms=hidden_terms,
        max_chars=int(settings.story_memory_global_max_chars or 400),
        turn_to=int(state.get("turn_count") or 0) or None,
    )
    return {
        "summary": summary,
        "objective": objective,
        "discovered_clues": discovered_clues,
        "known_conclusions": known_conclusions,
        "open_foreshadowing": open_foreshadowing,
        "relationships": relationships,
        "ending_ids": ending_ids,
        "world_facts": world_facts,
        "node_ids": [*resolved, current_node_id] if current_node_id else resolved,
    }


def _render_deterministic(
    session: Session,
    room: Any,
    state: dict[str, Any],
    run_sheet: dict[str, Any],
    plan: dict[str, Any],
    *,
    private_terms: list[str],
    hidden_terms: list[str],
) -> dict[str, Any]:
    evidence = _stage_evidence(
        session,
        room,
        state,
        run_sheet,
        plan,
        private_terms=private_terms,
        hidden_terms=hidden_terms,
    )
    scope = plan.get("scope") or active_scope(state)
    small_summaries: list[dict[str, Any]] = []
    for stage in sorted(
        plan.get("small_stages") or [], key=lambda item: int(item.get("order") or 0)
    ):
        stage_id = str(stage.get("stage_id") or "")
        item = evidence.get(stage_id) or {}
        summary = render_small_stage_summary(
            stage,
            objective=str(item.get("objective") or ""),
            snippets=list(item.get("snippets") or []),
            clue_items=list(item.get("clue_items") or []),
            scope=scope,
            private_terms=private_terms,
            hidden_terms=hidden_terms,
            turn_to=int(state.get("turn_count") or 0) or None,
            max_chars=int(settings.story_memory_stage_max_chars or 420),
        )
        small_summaries.append(summary)
    small_by_stage = {item["stage_id"]: item for item in small_summaries}
    big_summaries: list[dict[str, Any]] = []
    for big in sorted(
        plan.get("big_stages") or [], key=lambda item: int(item.get("order") or 0)
    ):
        children = [
            small_by_stage[stage_id]
            for stage_id in (big.get("node_stage_ids") or [])
            if stage_id in small_by_stage
        ]
        if not children:
            continue
        big_summaries.append(
            render_big_stage_summary(
                big,
                children,
                scope=scope,
                private_terms=private_terms,
                hidden_terms=hidden_terms,
                max_chars=int(settings.story_memory_big_max_chars or 360),
            )
        )
    global_info = _global_payload(
        room,
        state,
        run_sheet,
        plan,
        private_terms=private_terms,
        hidden_terms=hidden_terms,
    )
    return {
        "plan": plan,
        "scope": scope,
        "small": small_summaries,
        "big": big_summaries,
        "global": global_info["summary"],
        "global_info": global_info,
        "evidence": evidence,
    }


def _active_rows(
    session: Session,
    room_id: int,
    scope: dict[str, str],
) -> dict[str, StoryMemorySummary]:
    rows = list(
        session.scalars(
            select(StoryMemorySummary)
            .where(
                StoryMemorySummary.room_id == int(room_id),
                StoryMemorySummary.status == "active",
                StoryMemorySummary.chain_id == str(scope.get("chain_id") or ""),
                StoryMemorySummary.branch_id == str(scope.get("branch_id") or ""),
            )
            .order_by(
                StoryMemorySummary.version.desc(), StoryMemorySummary.id.desc()
            )
        ).all()
    )
    latest: dict[str, StoryMemorySummary] = {}
    for row in rows:
        key = f"{row.level}:{row.stage_id}"
        if key not in latest:
            latest[key] = row
    return latest


def _max_version(
    session: Session,
    room_id: int,
    scope: dict[str, str],
) -> int:
    rows = list(
        session.scalars(
            select(StoryMemorySummary.version).where(
                StoryMemorySummary.room_id == int(room_id),
                StoryMemorySummary.chain_id == str(scope.get("chain_id") or ""),
                StoryMemorySummary.branch_id == str(scope.get("branch_id") or ""),
            )
        ).all()
    )
    return max([int(item or 0) for item in rows] or [0])


def _row_dict(row: StoryMemorySummary) -> dict[str, Any]:
    return {
        "id": row.id,
        "room_id": row.room_id,
        "level": row.level,
        "stage_id": row.stage_id,
        "node_id": row.node_id,
        "act_id": row.act_id,
        "chain_id": row.chain_id,
        "branch_id": row.branch_id,
        "version": int(row.version or 0),
        "source": row.source,
        "status": row.status,
        "text": row.text,
        "summary": copy.deepcopy(row.summary_json or {}),
        "evidence": copy.deepcopy(row.evidence_json or {}),
        "source_event_ids": list(row.source_event_ids_json or []),
        "clue_ids": list(row.clue_ids_json or []),
        "turn_id": row.turn_id,
        "turn_from": row.turn_from,
        "turn_to": row.turn_to,
        "redacted_count": int(row.redacted_count or 0),
        "model": row.model,
        "llm_error": row.llm_error,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def _write_summary(
    session: Session,
    room_id: int,
    summary: dict[str, Any],
    *,
    scope: dict[str, str],
    source: str = "deterministic",
    status: str = "active",
    turn_id: str = "",
    model: str = "",
    llm_error: str = "",
    skip_if_same_text: bool = True,
) -> StoryMemorySummary | None:
    level = str(summary.get("level") or "")
    stage_id = str(summary.get("stage_id") or "")
    if not level or not stage_id:
        return None
    chain_id = str(scope.get("chain_id") or "")
    branch_id = str(scope.get("branch_id") or "")
    rows = list(
        session.scalars(
            select(StoryMemorySummary).where(
                StoryMemorySummary.room_id == int(room_id),
                StoryMemorySummary.level == level,
                StoryMemorySummary.stage_id == stage_id,
                StoryMemorySummary.chain_id == chain_id,
                StoryMemorySummary.branch_id == branch_id,
            )
        ).all()
    )
    active_rows = [row for row in rows if row.status == "active"]
    evidence = (
        summary.get("evidence") if isinstance(summary.get("evidence"), dict) else {}
    )
    expected_clue_ids = sorted(
        {str(item) for item in (evidence.get("clue_ids") or []) if str(item)}
    )
    if (
        status == "active"
        and source == "deterministic"
        and skip_if_same_text
        and active_rows
        and active_rows[0].source == "deterministic"
        and active_rows[0].text == str(summary.get("text") or "")
        and sorted(
            {str(item) for item in (active_rows[0].clue_ids_json or []) if str(item)}
        )
        == expected_clue_ids
        and (active_rows[0].evidence_json or {}) == evidence
        and str(active_rows[0].node_id or "")
        == str(summary.get("node_id") or "")[:64]
    ):
        return None
    next_version = max([int(row.version or 0) for row in rows] or [0]) + 1
    if status == "active":
        for row in active_rows:
            row.status = "superseded"
    summary_json = copy.deepcopy(summary)
    summary_json.update(
        {
            "version": next_version,
            "source": source,
            "scope": {"chain_id": chain_id, "branch_id": branch_id},
        }
    )
    text = str(summary.get("text") or "")
    row = StoryMemorySummary(
        room_id=int(room_id),
        level=level[:16],
        stage_id=stage_id[:120],
        node_id=str(summary.get("node_id") or "")[:64],
        act_id=str(summary.get("act_id") or "")[:64],
        chain_id=chain_id[:64],
        branch_id=branch_id[:64],
        version=next_version,
        source=source[:16],
        status=status[:16],
        text=text,
        summary_json=summary_json,
        evidence_json=copy.deepcopy(evidence),
        source_event_ids_json=[
            int(item)
            for item in (evidence.get("event_ids") or [])
            if isinstance(item, (int, float)) or str(item).isdigit()
        ][:50],
        clue_ids_json=[
            str(item) for item in (evidence.get("clue_ids") or []) if str(item)
        ][:50],
        turn_id=str(turn_id or summary.get("turn_id") or "")[:32],
        turn_from=(
            int(summary.get("turn_from"))
            if summary.get("turn_from") is not None
            else None
        ),
        turn_to=(
            int(summary.get("turn_to"))
            if summary.get("turn_to") is not None
            else None
        ),
        redacted_count=int(summary.get("redacted_count") or 0),
        model=str(model or "")[:120],
        llm_error=str(llm_error or "")[:300],
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def _llm_available(service_llm: Callable[[dict[str, Any]], str] | None) -> bool:
    if service_llm is not None:
        return True
    if not bool(settings.story_memory_llm_enabled):
        return False
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        return False
    return True


class StoryMemoryService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        *,
        llm_call: Callable[[dict[str, Any]], str] | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.llm_call = llm_call

    # ---------- 确定性摘要与节点边界触发 ----------

    def update_room_memory(
        self,
        session: Session,
        room: Any,
        *,
        turn_id: str = "",
        schedule_async: bool = True,
    ) -> dict[str, Any]:
        """在短事务内写入确定性分层摘要；事务提交后再异步调度 LLM 替换。"""
        state = dict(getattr(room, "state_json", None) or {})
        run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
        plan = derive_stage_plan(
            run_sheet,
            state,
            big_stage_span=int(settings.story_memory_big_stage_node_span or 3),
        )
        scope = plan.get("scope") or active_scope(state)
        private_terms, hidden_terms = collect_privacy_terms(session, room)
        rendered = _render_deterministic(
            session,
            room,
            state,
            run_sheet,
            plan,
            private_terms=private_terms,
            hidden_terms=hidden_terms,
        )
        written: list[dict[str, Any]] = []
        for item in rendered["small"]:
            row = _write_summary(
                session,
                room.id,
                item,
                scope=scope,
                source="deterministic",
                turn_id=turn_id,
            )
            if row is not None:
                written.append(
                    {"level": item["level"], "stage_id": item["stage_id"], "version": row.version}
                )
        for item in rendered["big"]:
            row = _write_summary(
                session,
                room.id,
                item,
                scope=scope,
                source="deterministic",
                turn_id=turn_id,
            )
            if row is not None:
                written.append(
                    {"level": item["level"], "stage_id": item["stage_id"], "version": row.version}
                )
        global_row = _write_summary(
            session,
            room.id,
            rendered["global"],
            scope=scope,
            source="deterministic",
            turn_id=turn_id,
        )
        if global_row is not None:
            written.append(
                {
                    "level": rendered["global"]["level"],
                    "stage_id": rendered["global"]["stage_id"],
                    "version": global_row.version,
                }
            )
        # 对账：分支跳节点/路由变化后，离开当前有效阶段的旧 active 摘要降级，
        # 保证当前作用域的 active 摘要集合始终与状态推导出的阶段集合一致。
        expected_keys = {
            f"{item.get('level')}:{item.get('stage_id')}"
            for item in [
                *(rendered.get("small") or []),
                *(rendered.get("big") or []),
                rendered.get("global"),
            ]
            if isinstance(item, dict) and item.get("level") and item.get("stage_id")
        }
        scope_chain = str(scope.get("chain_id") or "")
        scope_branch = str(scope.get("branch_id") or "")
        active_scope_rows = list(
            session.scalars(
                select(StoryMemorySummary).where(
                    StoryMemorySummary.room_id == int(room.id),
                    StoryMemorySummary.status == "active",
                    StoryMemorySummary.chain_id == scope_chain,
                    StoryMemorySummary.branch_id == scope_branch,
                )
            ).all()
        )
        retired: list[dict[str, Any]] = []
        for row in active_scope_rows:
            key = f"{row.level}:{row.stage_id}"
            if key in expected_keys:
                continue
            row.status = "superseded"
            retired.append(
                {
                    "level": row.level,
                    "stage_id": row.stage_id,
                    "version": int(row.version or 0),
                    "reason": "stage_no_longer_active",
                }
            )
        session.flush()
        scheduled: list[dict[str, Any]] = []
        if schedule_async and _llm_available(self.llm_call) and written:
            targets = [
                item
                for item in written
                if item["level"] in {LEVEL_SMALL, LEVEL_BIG}
            ]

            def _schedule_targets() -> None:
                for target in targets:
                    result = StoryMemoryEnhancer.schedule(
                        room.id,
                        target["level"],
                        target["stage_id"],
                        chain_id=str(scope.get("chain_id") or ""),
                        branch_id=str(scope.get("branch_id") or ""),
                        base_version=int(target.get("version") or 0),
                    )
                    scheduled.append({"stage_id": target["stage_id"], **result})

            try:
                register_post_commit(session, _schedule_targets)
            except Exception:  # noqa: BLE001
                pass
        return {
            "schema_version": STORY_MEMORY_SCHEMA_VERSION,
            "scope": scope,
            "written": written,
            "retired": retired,
            "scheduled": scheduled,
            "redacted_private_terms": len(private_terms),
            "hidden_terms": len(hidden_terms),
        }

    # ---------- 分层记忆读取/装配 ----------

    def build_hierarchical_memory(
        self,
        session: Session,
        room: Any,
        *,
        state: dict[str, Any],
        run_sheet: dict[str, Any],
        private_terms: list[str],
        hidden_terms: list[str],
        objective: str = "",
        resolved_titles: list[str] | None = None,
        remaining_titles: list[str] | None = None,
        discovered_clues: list[dict[str, Any]] | None = None,
        known_conclusions: list[dict[str, Any]] | None = None,
        open_foreshadowing: list[dict[str, Any]] | None = None,
        relationships: list[dict[str, Any]] | None = None,
        ending_ids: list[str] | None = None,
        world_facts: list[str] | None = None,
    ) -> dict[str, Any]:
        """组装当前作用域的分层记忆视图（LLM 版本优先，否则确定性摘要）。"""
        plan = derive_stage_plan(
            run_sheet,
            state,
            big_stage_span=int(
                settings.story_memory_big_stage_node_span or 3
            ),
        )
        scope = plan.get("scope") or active_scope(state)
        rendered = _render_deterministic(
            session,
            room,
            state,
            run_sheet,
            plan,
            private_terms=private_terms,
            hidden_terms=hidden_terms,
        )
        active = _active_rows(session, room.id, scope)
        small_summaries: list[dict[str, Any]] = []
        for item in rendered["small"]:
            key = f"{LEVEL_SMALL}:{item['stage_id']}"
            persisted = active.get(key)
            if persisted is not None and persisted.source == "llm" and persisted.text:
                chosen = {
                    **copy.deepcopy(persisted.summary_json or {}),
                    "level": LEVEL_SMALL,
                    "stage_id": persisted.stage_id,
                    "node_id": persisted.node_id,
                    "act_id": persisted.act_id,
                    "title": str(item.get("title") or ""),
                    "status": str(item.get("status") or ""),
                    "order": int(item.get("order") or 0),
                    "text": persisted.text,
                    "source": "llm",
                    "deterministic": False,
                    "version": int(persisted.version or 0),
                    "evidence": copy.deepcopy(persisted.evidence_json or {}),
                    "scope": scope,
                }
            else:
                chosen = dict(item)
                if persisted is not None:
                    chosen["version"] = int(persisted.version or 1)
                    chosen["source"] = str(persisted.source or "deterministic")
            small_summaries.append(chosen)
        small_by_stage = {item["stage_id"]: item for item in small_summaries}
        big_summaries: list[dict[str, Any]] = []
        for big in sorted(
            plan.get("big_stages") or [],
            key=lambda item: int(item.get("order") or 0),
        ):
            children = [
                small_by_stage[stage_id]
                for stage_id in (big.get("node_stage_ids") or [])
                if stage_id in small_by_stage
            ]
            if not children:
                continue
            key = f"{LEVEL_BIG}:{big.get('stage_id')}"
            persisted = active.get(key)
            if persisted is not None and persisted.source == "llm" and persisted.text:
                chosen = {
                    **copy.deepcopy(persisted.summary_json or {}),
                    "level": LEVEL_BIG,
                    "stage_id": persisted.stage_id,
                    "act_id": persisted.act_id,
                    "title": str(big.get("title") or big.get("act_id") or ""),
                    "status": str(big.get("status") or ""),
                    "order": int(big.get("order") or 0),
                    "text": persisted.text,
                    "source": "llm",
                    "deterministic": False,
                    "version": int(persisted.version or 0),
                    "evidence": copy.deepcopy(persisted.evidence_json or {}),
                    "scope": scope,
                }
            else:
                chosen = render_big_stage_summary(
                    big,
                    children,
                    scope=scope,
                    private_terms=private_terms,
                    hidden_terms=hidden_terms,
                    max_chars=int(settings.story_memory_big_max_chars or 360),
                )
                if persisted is not None:
                    chosen["version"] = int(persisted.version or 1)
                    chosen["source"] = str(persisted.source or "deterministic")
            big_summaries.append(chosen)
        global_summary = render_global_summary(
            run_sheet=run_sheet,
            objective=objective,
            resolved_titles=resolved_titles or [],
            remaining_titles=remaining_titles or [],
            discovered_clues=discovered_clues or [],
            known_conclusions=known_conclusions or [],
            open_foreshadowing=open_foreshadowing or [],
            relationships=relationships or [],
            ending_ids=ending_ids or [],
            world_facts=world_facts or [],
            node_ids=rendered["global_info"]["node_ids"],
            scope=scope,
            private_terms=private_terms,
            hidden_terms=hidden_terms,
            max_chars=int(settings.story_memory_global_max_chars or 400),
            turn_to=int(state.get("turn_count") or 0) or None,
        )
        persisted_global = active.get(f"{LEVEL_GLOBAL}:global")
        if persisted_global is not None:
            global_summary["version"] = int(persisted_global.version or 1)
        layers = select_memory_layers(
            global_summary=global_summary,
            big_summaries=big_summaries,
            small_summaries=small_summaries,
            small_budget=int(settings.memory_small_stage_budget or 320),
            big_budget=int(settings.memory_big_stage_budget or 220),
            global_budget=int(settings.memory_global_budget or 300),
            scope=scope,
        )
        layers["meta"]["persisted"] = {
            "active_rows": len(active),
            "llm_active": sum(
                1 for row in active.values() if row.source == "llm"
            ),
            "deterministic_active": sum(
                1 for row in active.values() if row.source == "deterministic"
            ),
        }
        return layers

    # ---------- LLM 语义摘要替换（异步 worker 或测试注入） ----------

    def _default_call(self, payload: dict[str, Any]) -> str:
        import httpx

        from app.infrastructure.llm.base import reasoning_effort_param

        model = (
            settings.story_memory_llm_model or settings.deepseek_model
        ).strip()
        system = (
            "你是跑团故事记忆压缩 Agent。请把给定阶段压缩成一段简洁中文记忆摘要，"
            "只复述已发生/已发现内容，不编造事实、不预测剧情、不提及未出现角色或未来节点，"
            "不包含任何角色暗线秘密。只输出 JSON：{\"summary\":\"...\",\"clue_ids\":[]}。"
        )
        body = {
            "model": model,
            "temperature": 0.2,
            "max_tokens": int(settings.story_memory_llm_max_tokens or 512),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            **reasoning_effort_param(),
        }
        started = time.perf_counter()
        headers = {
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        with httpx.Client(
            timeout=float(settings.story_memory_llm_timeout_seconds or 30.0)
        ) as client:
            response = client.post(
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=body,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        choice = data["choices"][0]
        content = str(choice["message"]["content"] or "")
        record_llm_usage(
            purpose="story_memory_summary",
            model=model,
            usage=data.get("usage"),
            latency_ms=(time.perf_counter() - started) * 1000,
            metadata={
                "stage_id": str(payload.get("stage_id") or ""),
                "level": str(payload.get("level") or ""),
            },
        )
        return content

    def enhance_stage_now(
        self,
        room_id: int,
        level: str,
        stage_id: str,
        *,
        chain_id: str = "",
        branch_id: str = "",
        llm_call: Callable[[dict[str, Any]], str] | None = None,
    ) -> dict[str, Any]:
        """读取短事务快照 → 事务外调用模型 → 校验 → 版本化替换/丢弃。"""
        service_call = llm_call or self.llm_call
        if not _llm_available(service_call):
            return {"ok": False, "fallback": "deterministic", "error": "llm_disabled"}
        with db_session() as session:
            room = self.repo.get_room(session, int(room_id))
            if room is None:
                return {"ok": False, "fallback": "deterministic", "error": "room_not_found"}
            state = dict(room.state_json or {})
            scope = active_scope(state)
            if (
                str(scope.get("chain_id") or "") != str(chain_id or "")
                or str(scope.get("branch_id") or "") != str(branch_id or "")
            ):
                return {"ok": False, "skipped": True, "reason": "scope_inactive"}
            run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
            plan = derive_stage_plan(
                run_sheet,
                state,
                big_stage_span=int(
                    settings.story_memory_big_stage_node_span or 3
                ),
            )
            private_terms, hidden_terms = collect_privacy_terms(session, room)
            rendered = _render_deterministic(
                session,
                room,
                state,
                run_sheet,
                plan,
                private_terms=private_terms,
                hidden_terms=hidden_terms,
            )
            deterministic_item = next(
                (
                    item
                    for item in [*rendered["small"], *rendered["big"]]
                    if item.get("level") == level
                    and item.get("stage_id") == stage_id
                ),
                None,
            )
            if deterministic_item is None:
                return {"ok": False, "skipped": True, "reason": "stage_not_found"}
            active = _active_rows(session, room.id, scope)
            persisted = active.get(f"{level}:{stage_id}")
            deterministic_text = str(
                (persisted.text if persisted is not None else deterministic_item.get("text"))
                or ""
            )
            discovered_clue_ids = sorted(
                {
                    str(clue.get("id") or "")
                    for clue in (run_sheet.get("clues") or [])
                    if isinstance(clue, dict)
                    and str(clue.get("id") or "")
                    in set(str(item) for item in (state.get("clues") or []))
                }
            )
            known_node_ids = [
                str(stage.get("node_id") or "")
                for stage in (plan.get("small_stages") or [])
                if stage.get("node_id")
            ]
            future_node_ids = list(plan.get("future_node_ids") or [])
            future_node_titles = list(plan.get("future_node_titles") or [])
            evidence = (
                deterministic_item.get("evidence")
                if isinstance(deterministic_item.get("evidence"), dict)
                else {}
            )
            prompt_payload = {
                "schema_version": STORY_MEMORY_SCHEMA_VERSION,
                "level": level,
                "stage_id": stage_id,
                "title": deterministic_item.get("title"),
                "node_kind": deterministic_item.get("node_kind"),
                "deterministic_summary": deterministic_text,
                "known_clue_ids": discovered_clue_ids,
                "evidence": evidence,
                "max_chars": int(
                    settings.story_memory_stage_max_chars
                    if level == LEVEL_SMALL
                    else settings.story_memory_big_max_chars
                ),
            }
            item_snapshot = copy.deepcopy(deterministic_item)
            model = (
                settings.story_memory_llm_model or settings.deepseek_model
            ).strip()
        started = time.perf_counter()
        raw = ""
        error = ""
        try:
            caller = service_call or self._default_call
            raw = str(caller(prompt_payload) or "")
        except Exception as exc:  # noqa: BLE001 - LLM 失败/超时回退确定性摘要
            error = str(exc)[:200]
        max_chars = int(
            settings.story_memory_stage_max_chars
            if level == LEVEL_SMALL
            else settings.story_memory_big_max_chars
        )
        validation = (
            validate_llm_summary(
                raw,
                deterministic_text=deterministic_text,
                private_terms=private_terms,
                hidden_terms=hidden_terms,
                future_node_titles=future_node_titles,
                future_node_ids=future_node_ids,
                known_node_ids=known_node_ids,
                known_clue_ids=discovered_clue_ids,
                max_chars=max_chars,
            )
            if not error
            else {"ok": False, "reasons": ["llm_error"], "text": "", "clue_ids": []}
        )
        with db_session() as session:
            room = self.repo.lock_room(session, int(room_id))
            if room is None:
                return {"ok": False, "fallback": "deterministic", "error": "room_not_found"}
            state = dict(room.state_json or {})
            current_scope = active_scope(state)
            if (
                str(current_scope.get("chain_id") or "") != str(chain_id or "")
                or str(current_scope.get("branch_id") or "") != str(branch_id or "")
            ):
                return {"ok": False, "skipped": True, "reason": "scope_inactive"}
            if not validation.get("ok"):
                reason_text = ",".join(validation.get("reasons") or []) or error or "rejected"
                row = _write_summary(
                    session,
                    room_id,
                    {
                        **item_snapshot,
                        "text": "",
                        "source": "llm",
                        "deterministic": False,
                    },
                    scope=current_scope,
                    source="llm",
                    status="discarded",
                    model=model,
                    llm_error=reason_text[:300],
                    skip_if_same_text=False,
                )
                return {
                    "ok": False,
                    "fallback": "deterministic",
                    "reasons": validation.get("reasons") or ["llm_error"],
                    "error": error or reason_text,
                    "discarded_id": row.id if row is not None else None,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            summary_payload = {
                **item_snapshot,
                "text": str(validation.get("text") or ""),
                "source": "llm",
                "deterministic": False,
                "clue_ids": list(validation.get("clue_ids") or []),
                "redacted_count": 0,
            }
            evidence_copy = (
                summary_payload.get("evidence")
                if isinstance(summary_payload.get("evidence"), dict)
                else {}
            )
            evidence_copy = copy.deepcopy(evidence_copy)
            if validation.get("clue_ids"):
                existing = list(evidence_copy.get("clue_ids") or [])
                for clue_id in validation["clue_ids"]:
                    if clue_id not in existing:
                        existing.append(clue_id)
                evidence_copy["clue_ids"] = existing
            summary_payload["evidence"] = evidence_copy
            summary_payload["model"] = model
            row = _write_summary(
                session,
                room_id,
                summary_payload,
                scope=current_scope,
                source="llm",
                status="active",
                model=model,
                skip_if_same_text=False,
            )
            return {
                "ok": True,
                "fallback": "",
                "version": int(row.version) if row is not None else 0,
                "row_id": int(row.id) if row is not None else 0,
                "source": "llm",
                "model": model,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "text": str(validation.get("text") or ""),
            }


def list_summaries(
    *,
    room_id: int | None = None,
    level: str = "",
    stage_id: str = "",
    active_only: bool = False,
    limit: int = 200,
) -> list[dict[str, Any]]:
    with db_session() as session:
        query = select(StoryMemorySummary).order_by(StoryMemorySummary.id.desc())
        if room_id is not None:
            query = query.where(StoryMemorySummary.room_id == int(room_id))
        if level:
            query = query.where(StoryMemorySummary.level == str(level)[:16])
        if stage_id:
            query = query.where(StoryMemorySummary.stage_id == str(stage_id)[:120])
        if active_only:
            query = query.where(StoryMemorySummary.status == "active")
        rows = list(
            session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
        )
        return [_row_dict(row) for row in rows]


def rollback_stage_summary(session: Session, row_id: int) -> dict[str, Any] | None:
    """把指定摘要版本重新设为 active，并把同阶段其他 active 版本标记 superseded。"""
    target = session.get(StoryMemorySummary, int(row_id))
    if target is None:
        return None
    rows = list(
        session.scalars(
            select(StoryMemorySummary).where(
                StoryMemorySummary.room_id == target.room_id,
                StoryMemorySummary.level == target.level,
                StoryMemorySummary.stage_id == target.stage_id,
                StoryMemorySummary.chain_id == target.chain_id,
                StoryMemorySummary.branch_id == target.branch_id,
            )
        ).all()
    )
    for row in rows:
        if row.id == target.id:
            row.status = "active"
        elif row.status == "active":
            row.status = "superseded"
    session.flush()
    return _row_dict(target)
