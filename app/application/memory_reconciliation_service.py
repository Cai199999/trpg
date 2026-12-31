"""状态 / 记忆对账服务：把持久化记忆层与权威事件账本、房间状态对齐。

范围（通用内核能力，三模式共享）：
- `story_memory_summary`：当前作用域必须有完整小/大/全局摘要；LLM 摘要必须不含秘密/未来节点，
  证据中的线索/节点/事件引用必须在权威账本内；确定性摘要必须与当前状态重渲染一致；
- legacy `memory.summary` 事件：历史摘要里的线索/节点必须是该事件之前已经发生的事实；
- `rag_retrieval_log`：候选/注入/使用引用的事件 seq/event_id 必须存在于房间事件账本；
- `session_archive`：终局归档的线索/节点/结局/角色快照必须与当前房间状态一致。

设计边界：
- 只读取 `room.state_json`、事件账本、角色卡与记忆表；不读 Prompt 内部推理；
- `repair=True` 只修复可重建的派生记忆（丢弃/降级过期摘要并重建确定性摘要、同步终局归档）；
  审计事件（legacy summary）与 RAG 日志保持不可变，发现不一致时报告为未修复问题；
- 不包含任何规则系统名词或模式分支。
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.memory_service import MemoryService
from app.config import settings
from app.application.story_memory_service import (
    StoryMemoryService,
    _render_deterministic,
    collect_privacy_terms,
)
from app.domain.session_overlay import effective_run_sheet
from app.domain.story_memory import (
    LEVEL_BIG,
    LEVEL_GLOBAL,
    LEVEL_SMALL,
    active_scope,
    derive_stage_plan,
    validate_llm_summary,
)
from app.infrastructure.db.models import (
    Event,
    RagRetrievalLog,
    Room,
    RoomCharacter,
    SessionArchive,
    StoryMemorySummary,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

MEMORY_RECONCILIATION_SCHEMA_VERSION = "memory_reconciliation.v1"


def _issue(
    code: str,
    message: str,
    *,
    entity: str = "",
    repairable: bool = False,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "entity": entity,
        "repairable": bool(repairable),
        "details": details or {},
    }


def _row_key(row: StoryMemorySummary) -> str:
    return f"{row.level}:{row.stage_id}"


def _row_node_refs(row: StoryMemorySummary) -> set[str]:
    refs: set[str] = set()
    if row.level == LEVEL_SMALL and row.node_id:
        refs.add(str(row.node_id))
    evidence = row.evidence_json if isinstance(row.evidence_json, dict) else {}
    if str(evidence.get("node_id") or "").strip():
        refs.add(str(evidence["node_id"]).strip())
    for item in evidence.get("node_ids") or []:
        if str(item).strip():
            refs.add(str(item).strip())
    return refs


def _row_clue_refs(row: StoryMemorySummary) -> set[str]:
    refs = {
        str(item).strip()
        for item in (row.clue_ids_json or [])
        if str(item).strip()
    }
    summary = row.summary_json if isinstance(row.summary_json, dict) else {}
    for item in summary.get("clue_ids") or []:
        if str(item).strip():
            refs.add(str(item).strip())
    evidence = row.evidence_json if isinstance(row.evidence_json, dict) else {}
    for item in evidence.get("clue_ids") or []:
        if str(item).strip():
            refs.add(str(item).strip())
    return refs


class MemoryReconciliationService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    # -------------------- 对外入口 --------------------

    def inspect(self, room_id: int, *, session: Session | None = None) -> dict[str, Any]:
        if session is not None:
            return self._run(session, int(room_id), repair=False, schedule_async=False)
        with db_session() as owned:
            return self._run(owned, int(room_id), repair=False, schedule_async=False)

    def reconcile(
        self,
        room_id: int,
        *,
        repair: bool = True,
        schedule_async: bool = False,
        session: Session | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return self._run(
                session,
                int(room_id),
                repair=repair,
                schedule_async=schedule_async,
            )
        with db_session() as owned:
            return self._run(
                owned,
                int(room_id),
                repair=repair,
                schedule_async=schedule_async,
            )

    # -------------------- 内部实现 --------------------

    def _run(
        self,
        session: Session,
        room_id: int,
        *,
        repair: bool,
        schedule_async: bool,
    ) -> dict[str, Any]:
        room = session.get(Room, room_id)
        if room is None:
            return {
                "schema_version": MEMORY_RECONCILIATION_SCHEMA_VERSION,
                "room_id": room_id,
                "ok": False,
                "issues": [
                    _issue("room_not_found", f"房间 {room_id} 不存在", entity="room")
                ],
                "repairs": [],
                "issue_count": 1,
                "repaired": False,
            }
        state = dict(room.state_json or {})
        scope = active_scope(state)
        initial = self._collect(session, room)
        repairs: list[dict[str, Any]] = []
        post_issues: list[dict[str, Any]] = list(initial["issues"])
        if repair:
            repairs = self._apply_repairs(
                session,
                room,
                initial["fixes"],
                schedule_async=schedule_async,
            )
            session.flush()
            after = self._collect(session, room)
            post_issues = list(after["issues"])
        return {
            "schema_version": MEMORY_RECONCILIATION_SCHEMA_VERSION,
            "room_id": room.id,
            "scope": scope,
            "checked": initial["checked"],
            "issues": initial["issues"],
            "issue_count": len(initial["issues"]),
            "repairs": repairs,
            "repair_count": len(repairs),
            "repaired": bool(repair),
            "post_issues": post_issues if repair else initial["issues"],
            "post_issue_count": len(post_issues),
            "ok": not post_issues,
        }

    def _collect(self, session: Session, room: Room) -> dict[str, Any]:
        state = dict(room.state_json or {})
        run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
        plan = derive_stage_plan(
            run_sheet,
            state,
            big_stage_span=int(
                settings.story_memory_big_stage_node_span or 3
            ),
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
        expected: dict[str, dict[str, Any]] = {}
        for item in [
            *(rendered.get("small") or []),
            *(rendered.get("big") or []),
            rendered.get("global"),
        ]:
            if isinstance(item, dict) and item.get("level") and item.get("stage_id"):
                expected[f"{item['level']}:{item['stage_id']}"] = item
        known_clues = {
            str(item) for item in (state.get("clues") or []) if str(item).strip()
        }
        known_nodes = {
            str(item) for item in (state.get("resolved_nodes") or []) if str(item).strip()
        }
        current_node = str(state.get("current_node_id") or "").strip()
        if current_node:
            known_nodes.add(current_node)
        known_clue_list = sorted(known_clues)
        known_node_list = sorted(known_nodes)
        future_node_ids = list(plan.get("future_node_ids") or [])
        future_node_titles = list(plan.get("future_node_titles") or [])

        issues: list[dict[str, Any]] = []
        fixes: list[dict[str, Any]] = []

        def fix_row(row_id: int, action: str, reason: str) -> None:
            fixes.append(
                {
                    "action": action,
                    "kind": "story_memory_row",
                    "row_id": int(row_id),
                    "reason": reason,
                }
            )

        event_rows = list(
            session.scalars(
                select(Event).where(Event.room_id == int(room.id)).order_by(Event.seq)
            ).all()
        )
        event_ids = {int(event.id) for event in event_rows}
        event_seqs = {int(event.seq) for event in event_rows}

        # ---- 1) StoryMemorySummary：当前作用域完整性、证据合法性、LLM 安全 ----
        rows = list(
            session.scalars(
                select(StoryMemorySummary)
                .where(StoryMemorySummary.room_id == int(room.id))
                .order_by(
                    StoryMemorySummary.version.desc(),
                    StoryMemorySummary.id.desc(),
                )
            ).all()
        )
        active_by_scope: dict[tuple[str, str], list[StoryMemorySummary]] = {}
        for row in rows:
            if row.status != "active":
                continue
            key = (str(row.chain_id or ""), str(row.branch_id or ""))
            active_by_scope.setdefault(key, []).append(row)

        # 1a) 所有作用域：重复 active、事件引用、隐私泄露（分支记录也需满足账本/脱敏）。
        for scope_rows in active_by_scope.values():
            grouped: dict[str, list[StoryMemorySummary]] = {}
            for row in scope_rows:
                grouped.setdefault(_row_key(row), []).append(row)
            for key, bucket in grouped.items():
                if len(bucket) <= 1:
                    continue
                ordered = sorted(
                    bucket,
                    key=lambda item: (int(item.version or 0), int(item.id or 0)),
                    reverse=True,
                )
                for stale in ordered[1:]:
                    issues.append(
                        _issue(
                            "story_memory_duplicate_active",
                            f"摘要 {key} 存在多个 active 版本",
                            entity=f"story_memory:{stale.id}",
                            repairable=True,
                            details={"stage_key": key, "keep_row_id": ordered[0].id},
                        )
                    )
                    fix_row(stale.id, "supersede", "duplicate_active")

        for row in rows:
            if row.status != "active":
                continue
            missing_event_ids = sorted(
                {
                    int(item)
                    for item in (row.source_event_ids_json or [])
                    if str(item).isdigit() or isinstance(item, (int, float))
                }
                - event_ids
            )
            if missing_event_ids:
                issues.append(
                    _issue(
                        "story_memory_missing_event_ref",
                        f"摘要 {row.level}:{row.stage_id} 引用了不存在的事件 id",
                        entity=f"story_memory:{row.id}",
                        repairable=True,
                        details={"missing_event_ids": missing_event_ids[:10]},
                    )
                )
                fix_row(row.id, "discard", "missing_event_ref")
            leaked_terms = [term for term in private_terms if term and term in row.text]
            if leaked_terms:
                issues.append(
                    _issue(
                        "story_memory_private_term_leak",
                        f"摘要 {row.level}:{row.stage_id} 包含秘密原文",
                        entity=f"story_memory:{row.id}",
                        repairable=True,
                        details={"term_count": len(leaked_terms)},
                    )
                )
                fix_row(row.id, "discard", "private_term_leak")

        # 1b) 当前作用域：必须与当前状态重渲染结果一致。
        current_rows = list(active_by_scope.get(
            (str(scope.get("chain_id") or ""), str(scope.get("branch_id") or "")),
            [],
        ))
        current_by_key: dict[str, list[StoryMemorySummary]] = {}
        for row in current_rows:
            current_by_key.setdefault(_row_key(row), []).append(row)
        for key in sorted(set(expected) - set(current_by_key)):
            issues.append(
                _issue(
                    "story_memory_missing_stage",
                    f"当前作用域缺少摘要：{key}",
                    entity=f"story_memory:{key}",
                    repairable=True,
                    details={"stage_key": key},
                )
            )
            fixes.append(
                {
                    "action": "rebuild_scope",
                    "kind": "story_memory_scope",
                    "reason": "missing_stage",
                    "stage_key": key,
                }
            )
        for key in sorted(set(current_by_key) - set(expected)):
            row = current_by_key[key][0]
            issues.append(
                _issue(
                    "story_memory_orphan_stage",
                    f"当前作用域存在已不存在的摘要阶段：{key}",
                    entity=f"story_memory:{row.id}",
                    repairable=True,
                    details={"stage_key": key},
                )
            )
            fix_row(row.id, "discard", "orphan_stage")

        for key, expected_item in expected.items():
            bucket = current_by_key.get(key) or []
            if not bucket:
                continue
            row = sorted(
                bucket,
                key=lambda item: (int(item.version or 0), int(item.id or 0)),
                reverse=True,
            )[0]
            expected_evidence = (
                expected_item.get("evidence")
                if isinstance(expected_item.get("evidence"), dict)
                else {}
            )
            expected_clues = {
                str(item) for item in (expected_evidence.get("clue_ids") or []) if str(item)
            }
            row_clues = _row_clue_refs(row)
            unknown_clues = sorted(row_clues - known_clues)
            if unknown_clues:
                issues.append(
                    _issue(
                        "story_memory_stale_clue_ref",
                        f"摘要 {key} 引用了未发现的线索：{unknown_clues}",
                        entity=f"story_memory:{row.id}",
                        repairable=True,
                        details={"unknown_clues": unknown_clues[:10]},
                    )
                )
                fix_row(row.id, "discard", "stale_clue_ref")
            missing_expected = sorted(expected_clues - row_clues)
            if missing_expected:
                issues.append(
                    _issue(
                        "story_memory_missing_clue_evidence",
                        f"摘要 {key} 缺少当前阶段已发现线索证据：{missing_expected}",
                        entity=f"story_memory:{row.id}",
                        repairable=True,
                        details={"missing_clues": missing_expected[:10]},
                    )
                )
                fix_row(row.id, "discard", "missing_clue_evidence")
            node_refs = _row_node_refs(row)
            stale_nodes = sorted(node_refs - known_nodes)
            if stale_nodes:
                issues.append(
                    _issue(
                        "story_memory_stale_node_ref",
                        f"摘要 {key} 引用了未到达节点：{stale_nodes}",
                        entity=f"story_memory:{row.id}",
                        repairable=True,
                        details={"unknown_nodes": stale_nodes[:10]},
                    )
                )
                fix_row(row.id, "discard", "stale_node_ref")
            if row.source == "llm":
                max_chars = int(
                    settings.story_memory_stage_max_chars
                    if row.level == LEVEL_SMALL
                    else settings.story_memory_big_max_chars
                )
                validation = validate_llm_summary(
                    row.text,
                    private_terms=private_terms,
                    hidden_terms=hidden_terms,
                    future_node_titles=future_node_titles,
                    future_node_ids=future_node_ids,
                    known_node_ids=known_node_list,
                    known_clue_ids=known_clue_list,
                    max_chars=max_chars,
                )
                if not validation.get("ok"):
                    reasons = list(validation.get("reasons") or [])
                    issues.append(
                        _issue(
                            "story_memory_llm_invalid",
                            f"LLM 摘要 {key} 校验失败：{reasons}",
                            entity=f"story_memory:{row.id}",
                            repairable=True,
                            details={"reasons": reasons},
                        )
                    )
                    fix_row(row.id, "discard", "llm_invalid")
                elif not str(row.text or "").strip():
                    issues.append(
                        _issue(
                            "story_memory_empty",
                            f"摘要 {key} 文本为空",
                            entity=f"story_memory:{row.id}",
                            repairable=True,
                        )
                    )
                    fix_row(row.id, "discard", "empty")
            else:
                expected_text = str(expected_item.get("text") or "")
                if row.source == "deterministic":
                    if str(row.text or "") != expected_text or row_clues != expected_clues:
                        issues.append(
                            _issue(
                                "story_memory_stale_deterministic",
                                f"确定性摘要 {key} 与当前状态不一致",
                                entity=f"story_memory:{row.id}",
                                repairable=True,
                                details={"stage_key": key},
                            )
                        )
                        fix_row(row.id, "discard", "stale_deterministic")
                else:
                    issues.append(
                        _issue(
                            "story_memory_unknown_source",
                            f"摘要 {key} source={row.source} 不受支持",
                            entity=f"story_memory:{row.id}",
                            repairable=True,
                        )
                    )
                    fix_row(row.id, "discard", "unknown_source")

        # ---- 2) legacy memory.summary：按写入时的历史前缀校验 ----
        discovered_so_far: set[str] = set()
        resolved_so_far: set[str] = set()
        legacy_count = 0
        for event in event_rows:
            payload = event.payload_json if isinstance(event.payload_json, dict) else {}
            if event.type == "clue.discovered":
                clue = payload.get("clue") if isinstance(payload.get("clue"), dict) else {}
                clue_id = str(clue.get("id") or payload.get("clue_id") or "").strip()
                if clue_id:
                    discovered_so_far.add(clue_id)
            elif event.type == "node.resolved":
                node_id = str(payload.get("node_id") or "").strip()
                if node_id:
                    resolved_so_far.add(node_id)
            elif event.type == "memory.summary":
                legacy_count += 1
                summary_clues = {
                    str(item) for item in (payload.get("clue_ids") or []) if str(item)
                }
                summary_nodes = {
                    str(item)
                    for item in (payload.get("resolved_nodes") or [])
                    if str(item)
                }
                missing_clues = sorted(summary_clues - discovered_so_far)
                missing_nodes = sorted(summary_nodes - resolved_so_far)
                if missing_clues or missing_nodes:
                    issues.append(
                        _issue(
                            "legacy_summary_ledger_mismatch",
                            f"memory.summary@{event.seq} 含当刻未发生事实",
                            entity=f"memory.summary:{event.seq}",
                            repairable=False,
                            details={
                                "missing_clues": missing_clues[:10],
                                "missing_nodes": missing_nodes[:10],
                            },
                        )
                    )

        # ---- 3) RAG 检索日志引用校验（审计不可变，只检测不修复） ----
        rag_rows = list(
            session.scalars(
                select(RagRetrievalLog)
                .where(RagRetrievalLog.room_id == int(room.id))
                .order_by(RagRetrievalLog.id.desc())
                .limit(200)
            ).all()
        )
        for log in rag_rows:
            payload = log.payload_json if isinstance(log.payload_json, dict) else {}
            ref_seqs: set[int] = set()
            ref_event_ids: set[int] = set()
            for candidate in payload.get("candidates") or []:
                if not isinstance(candidate, dict):
                    continue
                if candidate.get("seq") is not None:
                    ref_seqs.add(int(candidate["seq"]))
                if candidate.get("event_id") is not None:
                    ref_event_ids.add(int(candidate["event_id"]))
            injection = payload.get("injection") if isinstance(payload.get("injection"), dict) else {}
            for seq in injection.get("seqs") or []:
                if seq is not None:
                    ref_seqs.add(int(seq))
            for event_id in injection.get("event_ids") or []:
                if event_id is not None:
                    ref_event_ids.add(int(event_id))
            usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            for key in (
                "used_seqs",
                "lexical_used_seqs",
                "semantic_used_seqs",
                "unused_seqs",
            ):
                for seq in usage.get(key) or []:
                    if seq is not None:
                        ref_seqs.add(int(seq))
            missing_seqs = sorted(ref_seqs - event_seqs)
            missing_ids = sorted(ref_event_ids - event_ids)
            used_seqs = {
                int(item)
                for item in (usage.get("used_seqs") or [])
                if item is not None
            }
            injected_seqs = {
                int(item)
                for item in (injection.get("seqs") or [])
                if item is not None
            }
            outside = sorted(used_seqs - injected_seqs) if injected_seqs else []
            if missing_seqs or missing_ids or outside:
                issues.append(
                    _issue(
                        "rag_log_ref_mismatch",
                        f"RAG 日志 id={log.id} 引用了账本外事件或越界使用",
                        entity=f"rag_log:{log.id}",
                        repairable=False,
                        details={
                            "missing_seqs": missing_seqs[:10],
                            "missing_event_ids": missing_ids[:10],
                            "used_outside_injected": outside[:10],
                        },
                    )
                )

        # ---- 4) 终局归档与当前状态一致性（可重建） ----
        archive_count = 0
        archive_stale = False
        if str(room.status or "") == "ended":
            archives = list(
                session.scalars(
                    select(SessionArchive).where(
                        SessionArchive.room_id == int(room.id)
                    )
                ).all()
            )
            archive_count = len(archives)
            for archive in archives:
                run_summary = (
                    archive.run_sheet_summary
                    if isinstance(archive.run_sheet_summary, dict)
                    else {}
                )
                transcript = (
                    archive.transcript_json
                    if isinstance(archive.transcript_json, dict)
                    else {}
                )
                mismatches: list[str] = []
                if set(str(item) for item in (run_summary.get("clues") or [])) != known_clues:
                    mismatches.append("run_sheet_summary.clues")
                if list(run_summary.get("resolved_nodes") or []) != list(
                    state.get("resolved_nodes") or []
                ):
                    mismatches.append("run_sheet_summary.resolved_nodes")
                if str(run_summary.get("ending_id") or "") != str(
                    state.get("ending_id") or ""
                ):
                    mismatches.append("run_sheet_summary.ending_id")
                if int(transcript.get("turn_count") or 0) != int(
                    state.get("turn_count") or 0
                ):
                    mismatches.append("transcript.turn_count")
                if str(transcript.get("ending") or "") != str(state.get("ending") or ""):
                    mismatches.append("transcript.ending")
                if int(transcript.get("world_clock_min") or 0) != int(
                    state.get("world_clock_min") or 0
                ):
                    mismatches.append("transcript.world_clock_min")
                if mismatches:
                    archive_stale = True
                    issues.append(
                        _issue(
                            "session_archive_stale",
                            f"终局归档 id={archive.id} 与当前状态不一致：{mismatches}",
                            entity=f"session_archive:{archive.id}",
                            repairable=True,
                            details={"fields": mismatches},
                        )
                    )
        if archive_stale:
            fixes.append(
                {
                    "action": "sync_archive",
                    "kind": "session_archive",
                    "reason": "archive_stale",
                }
            )

        return {
            "issues": issues,
            "fixes": fixes,
            "checked": {
                "events": len(event_rows),
                "story_memory_active": sum(1 for row in rows if row.status == "active"),
                "story_memory_expected": len(expected),
                "legacy_summaries": legacy_count,
                "rag_logs": len(rag_rows),
                "session_archives": archive_count,
            },
        }

    def _apply_repairs(
        self,
        session: Session,
        room: Room,
        fixes: list[dict[str, Any]],
        *,
        schedule_async: bool,
    ) -> list[dict[str, Any]]:
        repairs: list[dict[str, Any]] = []
        rebuild_memory = False
        sync_archive = False
        for fix in fixes:
            kind = str(fix.get("kind") or "")
            if kind == "story_memory_row":
                row = session.get(StoryMemorySummary, int(fix["row_id"]))
                if row is None or row.status != "active":
                    continue
                action = str(fix.get("action") or "")
                if action == "supersede":
                    row.status = "superseded"
                    repairs.append(
                        {
                            **fix,
                            "applied": True,
                            "previous_status": "active",
                            "new_status": "superseded",
                        }
                    )
                elif action == "discard":
                    row.status = "discarded"
                    row.llm_error = (
                        f"memory_reconciliation:{fix.get('reason') or 'stale'}"
                    )[:300]
                    repairs.append(
                        {
                            **fix,
                            "applied": True,
                            "previous_status": "active",
                            "new_status": "discarded",
                        }
                    )
                rebuild_memory = True
            elif kind == "story_memory_scope":
                rebuild_memory = True
                repairs.append({**fix, "applied": True})
            elif kind == "session_archive":
                sync_archive = True
                repairs.append({**fix, "applied": True})
        if rebuild_memory:
            # 丢弃过期行后按当前权威状态重建确定性摘要（新版本 active）。
            StoryMemoryService(self.repo).update_room_memory(
                session,
                room,
                turn_id="",
                schedule_async=schedule_async,
            )
        if sync_archive and str(room.status or "") == "ended":
            MemoryService(self.repo).archive_room(session, room)
        return repairs


def reconcile_room_memory(
    room_id: int,
    *,
    repair: bool = False,
    repo: GameRepository | None = None,
) -> dict[str, Any]:
    """便捷入口：检查/修复房间记忆层与事件账本一致性。"""
    service = MemoryReconciliationService(repo)
    return service.reconcile(room_id, repair=repair) if repair else service.inspect(room_id)
