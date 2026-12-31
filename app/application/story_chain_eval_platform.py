"""故事链路测试中台：链级评测 API、持久化记录、汇总与房间链评测。

- 复用 `story_chain_quality_service.evaluate_story_chain_bundle`（占位/泄密/
  不可见角色检查 + branch_eval 硬门槛与 rubric）；
- 运行时链收束质量报告、基线根链质量报告与显式 API 评测都写入
  `story_chain_evaluation` 表，可在质量中台查询/汇总/趋势；
- 评测用量继续由 `branch_eval_platform` 写入 `llm_usage_record`（purpose=branch_eval）。
"""

from __future__ import annotations

import copy
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import func, select

from app.application.story_chain_quality_service import (
    evaluate_story_chain_bundle,
)
from app.config import settings
from app.domain.errors import GameError
from app.domain.play_mode import (
    character_hidden_terms,
    normalize_play_mode,
    room_play_mode,
)
from app.domain.story_chain import (
    CHAIN_MODE_BASELINE,
    CHAIN_MODE_TEMP,
    ROOT_CHAIN_ID,
    get_chain,
    list_chains,
)
from app.infrastructure.db.models import StoryChainEvaluation
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "story_chain_eval_platform.v1"


def _txt(value: Any) -> str:
    return str(value or "").strip()


def evaluation_to_dict(row: StoryChainEvaluation) -> dict[str, Any]:
    report_data = dict(row.report_json or {})
    return {
        "evaluation_id": int(row.id),
        "experiment": report_data.get("experiment") or {},
        "room_id": int(row.room_id) if row.room_id is not None else None,
        "chain_id": str(row.chain_id or ""),
        "parent_chain_id": str(row.parent_chain_id or ""),
        "depth": int(row.depth or 0),
        "mode": str(row.mode or ""),
        "play_mode": str(row.play_mode or ""),
        "role_visibility_policy": str(row.role_visibility_policy or ""),
        "source": str(row.source or ""),
        "passed": bool(row.passed),
        "score": row.score,
        "model": str(row.model or ""),
        "hard_gate_failed": [
            str(item) for item in (row.hard_gate_failed_json or []) if str(item)
        ],
        "report": dict(row.report_json or {}),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def record_evaluation(
    session,
    *,
    room_id: int | None,
    chain_id: str,
    report: dict[str, Any],
    parent_chain_id: str = "",
    depth: int = 0,
    mode: str = "",
    play_mode: str = "",
    role_visibility_policy: str = "",
    model: str = "",
    source: str = "runtime",
) -> dict[str, Any]:
    payload = report if isinstance(report, dict) else {}
    resolved_mode = _txt(mode or payload.get("mode"))
    resolved_play = normalize_play_mode(
        play_mode or payload.get("play_mode") or "roleplay"
    )
    llm = payload.get("llm") if isinstance(payload.get("llm"), dict) else {}
    rubric = llm.get("rubric") if isinstance(llm.get("rubric"), dict) else {}
    score = payload.get("score")
    if score is None and rubric.get("score") is not None:
        score = rubric.get("score")
    row = StoryChainEvaluation(
        room_id=int(room_id) if room_id is not None else None,
        chain_id=_txt(chain_id or payload.get("chain_id"))[:80],
        parent_chain_id=_txt(parent_chain_id)[:80],
        depth=max(0, int(depth or 0)),
        mode=resolved_mode[:24],
        play_mode=resolved_play[:24],
        role_visibility_policy=_txt(
            role_visibility_policy or payload.get("role_visibility_policy")
        )[:16],
        source=_txt(source)[:32] or "runtime",
        passed=bool(payload.get("passed")),
        score=float(score) if isinstance(score, (int, float)) else None,
        model=_txt(model or payload.get("model"))[:120],
        hard_gate_failed_json=[
            str(item) for item in (payload.get("hard_gate_failed") or [])
        ],
        report_json=copy.deepcopy(payload),
    )
    session.add(row)
    session.flush()
    _sync_experience_candidates(session, row)
    return evaluation_to_dict(row)


def _sync_experience_candidates(session, row: StoryChainEvaluation) -> None:
    """失败评测自动沉淀脱敏候选经验卡；状态仍为 candidate，等待回归与人工 rollout。"""
    if bool(row.passed):
        return
    try:
        from app.domain.narrative_quality_platform import (
            DETERMINISTIC_EXPERIENCE_TEMPLATES,
        )
        from app.infrastructure.db.models import NarrativeExperience, utcnow

        codes = [
            str(item)
            for item in (row.hard_gate_failed_json or [])
            if str(item)
        ]
        now = utcnow()
        for code in codes:
            template = DETERMINISTIC_EXPERIENCE_TEMPLATES.get(code)
            if not template:
                continue
            dimension = str(template.get("dimension") or "narrative_craft")
            pattern_key = str(template.get("pattern_key") or code)[:96]
            constraint_text = str(template.get("constraint_text") or "")
            principle = str(template.get("principle") or "")
            fingerprint = hashlib.sha256(
                f"{principle} {constraint_text}".strip().encode("utf-8")
            ).hexdigest()[:32]
            existing = session.scalar(
                select(NarrativeExperience).where(
                    NarrativeExperience.dimension == dimension,
                    NarrativeExperience.pattern_key == pattern_key,
                    NarrativeExperience.constraint_fingerprint == fingerprint,
                )
            )
            threshold = max(
                1,
                int(
                    getattr(
                        settings,
                        "experience_auto_validate_min_occurrences",
                        3,
                    )
                    or 3
                ),
            )
            if existing is not None:
                existing.occurrences = int(existing.occurrences or 0) + 1
                existing.updated_at = now
                if (
                    str(existing.status or "") == "candidate"
                    and int(existing.occurrences or 0) >= threshold
                ):
                    history = list(existing.review_history_json or [])
                    history.append(
                        {
                            "from": "candidate",
                            "to": "validated",
                            "note": f"auto validate: occurrences={existing.occurrences} >= {threshold}",
                            "at": now.isoformat(),
                        }
                    )
                    existing.review_history_json = history
                    existing.status = "validated"
                continue
            history = [
                {
                    "from": "",
                    "to": "candidate",
                    "note": f"auto from story_chain_evaluation#{row.id}: {code}",
                    "at": now.isoformat(),
                }
            ]
            initial_status = "candidate"
            if threshold <= 1:
                initial_status = "validated"
                history.append(
                    {
                        "from": "candidate",
                        "to": "validated",
                        "note": "auto validate: threshold=1",
                        "at": now.isoformat(),
                    }
                )
            session.add(
                NarrativeExperience(
                    evaluation_id=None,
                    artifact_id=None,
                    source="story_chain_eval",
                    dimension=dimension,
                    pattern_key=pattern_key,
                    constraint_fingerprint=fingerprint,
                    pattern=str(template.get("pattern") or ""),
                    principle=principle,
                    constraint_text=constraint_text,
                    check_hint=str(template.get("check_hint") or ""),
                    occurrences=1,
                    status=initial_status,
                    review_history_json=history,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.flush()
    except Exception:  # noqa: BLE001 - 经验候选失败不阻断评测入库
        pass


def persist_evaluation(**kwargs: Any) -> dict[str, Any]:
    with db_session() as session:
        return record_evaluation(session, **kwargs)


def list_evaluations(
    *,
    room_id: int | None = None,
    chain_id: str = "",
    mode: str = "",
    play_mode: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    with db_session() as session:
        query = select(StoryChainEvaluation).order_by(
            StoryChainEvaluation.id.desc()
        )
        if room_id is not None:
            query = query.where(StoryChainEvaluation.room_id == int(room_id))
        if _txt(chain_id):
            query = query.where(StoryChainEvaluation.chain_id == _txt(chain_id))
        if _txt(mode):
            query = query.where(StoryChainEvaluation.mode == _txt(mode))
        if _txt(play_mode):
            query = query.where(
                StoryChainEvaluation.play_mode == normalize_play_mode(play_mode)
            )
        rows = session.scalars(
            query.limit(max(1, min(int(limit or 50), 500)))
        ).all()
        return [evaluation_to_dict(row) for row in rows]


def get_evaluation(evaluation_id: int) -> dict[str, Any]:
    with db_session() as session:
        row = session.get(StoryChainEvaluation, int(evaluation_id))
        if row is None:
            raise GameError(
                "STORY_CHAIN_EVALUATION_NOT_FOUND", "故事链路评测记录不存在", 404
            )
        return evaluation_to_dict(row)


def summary(*, window_days: int | None = None) -> dict[str, Any]:
    with db_session() as session:
        rows = list(
            session.scalars(
                select(StoryChainEvaluation).order_by(
                    StoryChainEvaluation.id.desc()
                )
            ).all()
        )
    if window_days is not None and int(window_days) > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
        filtered_rows = []
        for row in rows:
            created = row.created_at
            if created is None:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= cutoff:
                filtered_rows.append(row)
        rows = filtered_rows
    scores = [float(row.score) for row in rows if row.score is not None]
    by_mode: dict[str, dict[str, int]] = {}
    by_play_mode: dict[str, dict[str, int]] = {}
    by_experiment: dict[str, dict[str, Any]] = {}
    by_stage: dict[str, dict[str, int]] = {}
    release_total = 0
    release_passed = 0
    failed_codes: dict[str, int] = {}
    for row in rows:
        report_payload = (
            row.report_json if isinstance(row.report_json, dict) else {}
        )
        stage_key = str(
            report_payload.get("stage") or row.mode or "unknown"
        )
        for bucket, key in (
            (by_mode, str(row.mode or "unknown")),
            (by_play_mode, str(row.play_mode or "unknown")),
            (by_stage, stage_key),
        ):
            item = bucket.setdefault(key, {"total": 0, "passed": 0, "failed": 0})
            item["total"] += 1
            if bool(row.passed):
                item["passed"] += 1
            else:
                item["failed"] += 1
        if stage_key == "completion":
            release_total += 1
            if bool(row.passed):
                release_passed += 1
        experiment = (
            (row.report_json or {}).get("experiment")
            if isinstance(row.report_json, dict)
            else {}
        )
        if isinstance(experiment, dict) and experiment.get("experiment_id"):
            exp_key = f"{experiment.get('experiment_id')}:{experiment.get('variant') or '?'}"
            exp_item = by_experiment.setdefault(
                exp_key,
                {
                    "experiment_id": str(experiment.get("experiment_id")),
                    "variant": str(experiment.get("variant") or ""),
                    "total": 0,
                    "passed": 0,
                    "failed": 0,
                },
            )
            exp_item["total"] += 1
            if bool(row.passed):
                exp_item["passed"] += 1
            else:
                exp_item["failed"] += 1
        for code in row.hard_gate_failed_json or []:
            failed_codes[str(code)] = failed_codes.get(str(code), 0) + 1
    passed_total = sum(1 for row in rows if bool(row.passed))
    return {
        "schema_version": SCHEMA_VERSION,
        "total": len(rows),
        "passed": passed_total,
        "failed": len(rows) - passed_total,
        "pass_rate": round(passed_total / len(rows), 3) if rows else 0.0,
        "average_score": round(sum(scores) / len(scores), 2) if scores else None,
        "by_mode": by_mode,
        "by_play_mode": by_play_mode,
        "by_experiment": by_experiment,
        "by_stage": by_stage,
        "window_days": int(window_days) if window_days else None,
        "release_evaluations": release_total,
        "release_passed": release_passed,
        "release_pass_rate": (
            round(release_passed / release_total, 3) if release_total else 0.0
        ),
        "hard_gate_failed_counts": dict(
            sorted(failed_codes.items(), key=lambda item: (-item[1], item[0]))
        ),
        "latest": evaluation_to_dict(rows[0]) if rows else None,
    }


def evaluate_bundle(
    bundle: dict[str, Any],
    *,
    use_llm: bool | None = None,
    llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    persist: bool = True,
    room_id: int | None = None,
    chain_id: str = "",
    source: str = "api",
    session=None,
) -> dict[str, Any]:
    payload = bundle if isinstance(bundle, dict) else {}
    report = evaluate_story_chain_bundle(
        payload, llm_call=llm_call, use_llm=use_llm
    )
    report["source"] = source
    resolved_room_id = (
        room_id if room_id is not None else payload.get("room_id")
    )
    resolved_chain_id = _txt(
        chain_id or payload.get("chain_id") or payload.get("branch_id")
    )
    record = (
        payload.get("branch_record")
        if isinstance(payload.get("branch_record"), dict)
        else {}
    )
    if persist:
        kwargs = {
            "room_id": resolved_room_id,
            "chain_id": resolved_chain_id,
            "report": report,
            "parent_chain_id": _txt(
                payload.get("parent_chain_id") or record.get("parent_chain_id")
            ),
            "depth": int(payload.get("depth") or record.get("depth") or 0),
            "mode": _txt(report.get("mode")),
            "play_mode": _txt(report.get("play_mode")),
            "role_visibility_policy": _txt(
                report.get("role_visibility_policy")
            ),
            "model": _txt(payload.get("model") or report.get("model")),
            "source": source,
        }
        if session is not None:
            saved = record_evaluation(session, **kwargs)
        else:
            saved = persist_evaluation(**kwargs)
        report["evaluation_id"] = saved["evaluation_id"]
        report["room_id"] = saved["room_id"]
    return report


def _hidden_character_terms_for_room(session, room, state: dict[str, Any]) -> list[str]:
    from app.domain.rulesets.spi import active_sheet_for as active_sheet

    play_mode = room_play_mode(room)
    terms: list[str] = []
    for member in GameRepositoryProxy().list_members(session, room.id):
        if str(getattr(member, "role", "") or "") == "gm":
            continue
        room_character = GameRepositoryProxy().get_room_character_for_member(
            session, room.id, member.id
        )
        if room_character is None:
            continue
        sheet = active_sheet(room_character)
        terms.extend(
            character_hidden_terms(
                sheet,
                play_mode=play_mode,
                story_injection=getattr(room_character, "story_injection", ""),
            )
        )
    return terms[:20]


class GameRepositoryProxy:
    """延迟获取仓库实例，避免本模块导入期依赖仓库实现。"""

    def __getattr__(self, name: str):
        from app.infrastructure.db.repository import GameRepository

        return getattr(GameRepository(), name)


def _baseline_report(
    chain: dict[str, Any],
    play_mode: str,
    *,
    experiment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stored = (
        chain.get("quality_report")
        if isinstance(chain.get("quality_report"), dict)
        else {}
    )
    narrative = (
        stored.get("narrative_quality_gate")
        if isinstance(stored.get("narrative_quality_gate"), dict)
        else {}
    )
    generation = (
        stored.get("generation_gate")
        if isinstance(stored.get("generation_gate"), dict)
        else {}
    )
    failed = [
        str(item)
        for item in (narrative.get("hard_gate_failed") or [])
        if str(item)
    ]
    return {
        "schema_version": "story_chain_evaluation.v1",
        "stage": "baseline",
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "experiment": experiment if isinstance(experiment, dict) else {},
        "chain_id": _txt(chain.get("chain_id")) or ROOT_CHAIN_ID,
        "mode": CHAIN_MODE_BASELINE,
        "play_mode": normalize_play_mode(play_mode or chain.get("play_mode")),
        "role_visibility_policy": _txt(chain.get("role_visibility_policy")),
        "passed": bool(stored.get("passed", False)),
        "score": narrative.get("score"),
        "hard_gate_failed": failed,
        "issues": [],
        "llm": {},
        "branch_eval_schema": "",
        "rubric_version": _txt(narrative.get("rubric_version")),
        "generation_gate_passed": bool(generation.get("passed", True)),
    }


def evaluate_room_chain(
    room_id: int,
    chain_id: str = "",
    *,
    use_llm: bool | None = None,
    llm_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """对实际房间的故事链路构建评测包并写入测试中台。"""
    from app.domain.session_overlay import effective_run_sheet
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository

    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, int(room_id))
        if room is None:
            raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
        state = copy.deepcopy(room.state_json or {})
        base_sheet = copy.deepcopy(room.run_sheet_json or {})
        target = get_chain(state, chain_id) if _txt(chain_id) else None
        if target is None:
            runtime_chains = [
                item
                for item in list_chains(state)
                if str(item.get("chain_id") or "") != ROOT_CHAIN_ID
            ]
            runtime_chains.sort(
                key=lambda item: _txt(item.get("updated_at")), reverse=True
            )
            target = runtime_chains[0] if runtime_chains else get_chain(
                state, ROOT_CHAIN_ID
            )
        if target is None:
            raise GameError(
                "STORY_CHAIN_NOT_FOUND", "该房间没有可评测的故事链路", 404
            )
        play_mode = room_play_mode(room)
        target_chain_id = _txt(target.get("chain_id"))
        is_baseline = (
            _txt(target.get("mode")) == CHAIN_MODE_BASELINE
            or target_chain_id == ROOT_CHAIN_ID
        )
        if is_baseline:
            report = _baseline_report(
                target,
                play_mode,
                experiment=(
                    state.get("quality_experiment")
                    if isinstance(state.get("quality_experiment"), dict)
                    else None
                ),
            )
            report["room_id"] = int(room.id)
            report["source"] = "room_evaluation"
            if persist:
                saved = record_evaluation(
                    session,
                    room_id=int(room.id),
                    chain_id=target_chain_id,
                    report=report,
                    parent_chain_id="",
                    depth=int(target.get("depth") or 0),
                    mode=CHAIN_MODE_BASELINE,
                    play_mode=play_mode,
                    role_visibility_policy=_txt(
                        target.get("role_visibility_policy")
                    ),
                    source="room_evaluation",
                )
                report["evaluation_id"] = saved["evaluation_id"]
            return report
        effective = effective_run_sheet(base_sheet, state)
        node_ids = [str(item) for item in (target.get("node_ids") or [])]
        nodes = [
            node
            for node in (effective.get("key_nodes") or [])
            if isinstance(node, dict) and str(node.get("id") or "") in set(node_ids)
        ]
        trigger = (
            target.get("trigger")
            if isinstance(target.get("trigger"), dict)
            else {}
        )
        archived_path = list(target.get("archived_path") or [])
        chain_mode = _txt(target.get("mode"))
        if chain_mode == CHAIN_MODE_TEMP:
            branch_mode = "return"
        elif _txt(target.get("ending_id")) or _txt(target.get("status")) in {
            "ended",
            "failed",
        }:
            branch_mode = "ending"
        else:
            branch_mode = "fork"
        budget = (
            target.get("budget") if isinstance(target.get("budget"), dict) else {}
        )
        anchor = (
            _txt(trigger.get("anchor_node_id"))
            or (node_ids[0] if node_ids else "")
        )
        branch_record = {
            "branch_id": target_chain_id,
            "chain_id": target_chain_id,
            "mode": branch_mode,
            "role": "new_mainline",
            "status": _txt(target.get("status")),
            "anchor_node_id": anchor,
            "node_ids": node_ids,
            "archived_path": archived_path,
            "archived_from_node_id": "",
            "branch_facts": copy.deepcopy(target.get("facts") or []),
            "summary": _txt(target.get("summary")),
            "ending_id": _txt(target.get("ending_id")),
            "depth": max(1, int(target.get("depth") or 1)),
            "turns": len(node_ids),
            "continuations": max(0, len(node_ids) - 1),
            "max_nodes": int(budget.get("max_nodes") or 12),
            "max_turns": int(budget.get("max_turns") or 12),
            "tokens_used": int(target.get("tokens_used") or 0),
            "token_budget": int(budget.get("token_budget") or 0),
            "pre_fork_state": {},
        }
        events: list[dict[str, Any]] = []
        for event in repo.list_events(session, int(room.id)):
            event_type = _txt(event.get("type"))
            if event_type.startswith("story.branch.") or event_type in {
                "story.node.generated",
                "story.chain.completed",
            }:
                payload = (
                    event.get("payload")
                    if isinstance(event.get("payload"), dict)
                    else {}
                )
                events.append({"type": event_type, **payload})
        data = {
            "experiment": (
                state.get("quality_experiment")
                if isinstance(state.get("quality_experiment"), dict)
                else {}
            ),
            "chain_id": target_chain_id,
            "parent_chain_id": _txt(target.get("parent_chain_id")),
            "depth": int(target.get("depth") or 0),
            "mode": branch_mode,
            "play_mode": play_mode,
            "base_sheet": base_sheet,
            "after_sheet": effective,
            "before_state": {
                "clues": [],
                "resolved_nodes": [],
                "ending_id": "",
                "current_node_id": anchor,
            },
            "after_state": {
                "clues": list(state.get("clues") or []),
                "resolved_nodes": list(state.get("resolved_nodes") or []),
                "ending_id": _txt(state.get("ending_id"))
                or _txt(target.get("ending_id")),
                "current_node_id": _txt(state.get("current_node_id")),
            },
            "branch_record": branch_record,
            "branch_facts": copy.deepcopy(target.get("facts") or []),
            "nodes": nodes,
            "events": events,
            "hidden_character_terms": _hidden_character_terms_for_room(
                session, room, state
            ),
        }
        return evaluate_bundle(
            data,
            use_llm=use_llm,
            llm_call=llm_call,
            persist=persist,
            room_id=int(room.id),
            chain_id=target_chain_id,
            source="room_evaluation",
            session=session,
        )
