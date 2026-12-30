"""单回合调试快照：只归档，不改变路由、检定或叙事。

每次行动/开局/提问作答生成一条 turn_snapshot，字段对齐诊断框架：
输入、意图、关键节点、候选路径、前置条件、路由、RAG、原始 LLM 输出、
工具结果、最终叙事、节点推进、次要节点、重规划与结局可达性。
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.keeper_policy import KEEPER_CONTRACT_ID
from app.application.mode_agent import agent_config_for_room
from app.application.rag_usage_service import evaluate_rag_usage
from app.config import settings
from app.domain.narrative_signals import evaluate_narrative_signals
from app.domain.story_blueprint import blueprint_summary, check_projection_drift
from app.application.reachability_service import ending_reachability
from app.infrastructure.db.models import Room, TurnSnapshot


def _clip(value: Any, limit: int = 4000) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…"


def _rag_items(retrieval: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(retrieval, dict):
        return []
    items = []
    for item in (retrieval.get("items") or [])[:10]:
        items.append(
            {
                "seq": item.get("seq"),
                "type": item.get("type"),
                "role": item.get("role"),
                "score": item.get("score"),
                "source": item.get("source") or "unknown",
                "redacted": bool(item.get("redacted")),
                "text": _clip(item.get("text"), 300),
            }
        )
    return items


def _ngrams(text: str, size: int) -> set[str]:
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    return {
        "".join(chars[index : index + size]) for index in range(len(chars) - size + 1)
    }


def _rag_used_items(
    items: list[dict[str, Any]], narrative: str, action: str
) -> list[dict[str, Any]]:
    """判断哪些检索项进入了叙事：确定性短语 + 可选语义判定（见 rag_usage_service）。"""
    return evaluate_rag_usage(items, narrative, action)["used"]


def graph_snapshot(
    run_sheet: dict[str, Any] | None,
    current_node_id: str | None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """只读图检查：结构可达 + 结局条件的语义可达性。"""
    run_sheet = run_sheet or {}
    nodes = {
        str(node.get("id")): node
        for node in run_sheet.get("key_nodes", [])
        if node.get("id")
    }
    adjacency: dict[str, list[str]] = {}
    for node_id, node in nodes.items():
        adjacency[node_id] = [
            str(link.get("to"))
            for link in node.get("links") or []
            if link.get("to") and str(link.get("to")) in nodes
        ]

    start = str(current_node_id or "")
    reachable: set[str] = set()
    if start in nodes:
        stack = [start]
        while stack:
            node_id = stack.pop()
            if node_id in reachable:
                continue
            reachable.add(node_id)
            stack.extend(adjacency.get(node_id, []))

    cycles: list[list[str]] = []

    def _visit(node_id: str, path: list[str], visiting: set[str]) -> None:
        if len(cycles) >= 3:
            return
        if node_id in visiting:
            index = path.index(node_id) if node_id in path else 0
            cycles.append(path[index:] + [node_id])
            return
        visiting.add(node_id)
        path.append(node_id)
        for nxt in adjacency.get(node_id, []):
            _visit(nxt, path, visiting)
        path.pop()
        visiting.discard(node_id)

    for node_id in adjacency:
        _visit(node_id, [], set())
        if len(cycles) >= 3:
            break

    endings = [
        {
            "id": ending.get("id"),
            "summary": _clip(ending.get("summary"), 160),
        }
        for ending in run_sheet.get("endings", [])
    ]
    semantic = ending_reachability(run_sheet, state or {}, start)
    return {
        "current_node": start,
        "reachable_nodes": sorted(reachable),
        "unreachable_nodes": sorted(set(nodes) - reachable),
        "cycles": cycles,
        "ending_count": len(endings),
        "endings": endings,
        "semantic_reachable_ending_ids": semantic["reachable_ending_ids"],
        "semantic_blocked_ending_ids": semantic["blocked_ending_ids"],
        "semantic_unknown_ending_ids": semantic["unknown_ending_ids"],
        "semantic_resources": semantic["resources"],
        "semantic_endings": semantic["endings"],
    }


SemanticEvaluator = Callable[..., dict[str, Any]]


def backfill_pending_rag_semantics(
    session: Session,
    room_id: int | None = None,
    *,
    limit: int = 200,
    evaluator: SemanticEvaluator | None = None,
) -> dict[str, int]:
    """补齐延迟语义判定：只处理 rag_semantic_status=pending 的快照并回写 payload。"""
    statement = select(TurnSnapshot).order_by(TurnSnapshot.id)
    if room_id is not None:
        statement = statement.where(TurnSnapshot.room_id == int(room_id))
    rows = list(session.scalars(statement).all())
    pending_before = 0
    updated = 0
    failed = 0
    status_counts: Counter[str] = Counter()
    evaluate = evaluator or evaluate_rag_usage
    for row in rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        if str(payload.get("rag_semantic_status") or "") != "pending":
            continue
        pending_before += 1
        if pending_before > max(1, int(limit)):
            break
        items = [
            item
            for item in (payload.get("rag_recalled_items") or [])
            if isinstance(item, dict)
        ]
        narrative = str(payload.get("final_narrative") or "")
        action = str(payload.get("player_input") or "")
        try:
            usage = evaluate(items, narrative, action)
        except Exception as exc:  # noqa: BLE001 - 衍生统计失败不阻断读取
            usage = {
                "used": [],
                "lexical_count": int(
                    payload.get("rag_lexical_used_count") or 0
                ),
                "semantic_count": 0,
                "used_count": 0,
                "match_types": [],
                "semantic_status": "failed",
                "semantic_error": str(exc)[:200],
                "semantic_pending": False,
            }
        new_payload = copy.deepcopy(payload)
        used = usage.get("used") or []
        new_payload["rag_used_count"] = int(
            usage.get("used_count", len(used)) or 0
        )
        new_payload["rag_used_seqs"] = [
            item.get("seq") for item in used if isinstance(item, dict)
        ]
        new_payload["rag_used_sources"] = dict(
            Counter(
                item.get("source") or "unknown"
                for item in used
                if isinstance(item, dict)
            )
        )
        new_payload["rag_lexical_used_count"] = int(
            usage.get("lexical_count") or 0
        )
        new_payload["rag_semantic_used_count"] = int(
            usage.get("semantic_count") or 0
        )
        new_payload["rag_used_match_types"] = list(
            usage.get("match_types") or []
        )
        new_payload["rag_semantic_status"] = str(
            usage.get("semantic_status") or ""
        )
        new_payload["rag_semantic_pending"] = bool(
            usage.get("semantic_pending")
        )
        new_payload["rag_semantic_pending_count"] = int(
            usage.get("semantic_pending_count") or 0
        )
        new_payload["rag_semantic_threshold"] = usage.get(
            "semantic_threshold", payload.get("rag_semantic_threshold")
        )
        new_payload["rag_semantic_error"] = str(
            usage.get("semantic_error") or ""
        )
        row.payload_json = new_payload
        session.add(row)
        rag_log_id = payload.get("rag_log_id")
        if rag_log_id:
            try:
                from app.application.rag_log_service import update_usage

                update_usage(
                    session,
                    int(rag_log_id),
                    usage=usage,
                    items=items,
                )
            except Exception:  # noqa: BLE001 - 观测回写失败不阻断补齐流程
                pass
        updated += 1
        status = str(usage.get("semantic_status") or "")
        status_counts[status] += 1
        if status == "failed":
            failed += 1
    if updated:
        session.flush()
    return {
        "pending_scanned": pending_before,
        "updated": updated,
        "failed": failed,
        "statuses": dict(status_counts),
    }


class DebugSnapshotService:
    def record(
        self,
        session: Session,
        room: Room,
        *,
        turn_id: str,
        player_input: str = "",
        entry_kind: str = "action",
        intent_label: str = "unclassified",
        intent_source: str = "",
        intent_confidence: float | None = None,
        intent_signals: list[str] | None = None,
        intent_alternatives: list[dict[str, Any]] | None = None,
        current_node: str | None = None,
        candidate_next_nodes: list[dict[str, Any]] | None = None,
        precondition_status: list[dict[str, Any]] | None = None,
        routing_decision: dict[str, Any] | None = None,
        routing_reason: str = "",
        guide_strategy: str = "",
        guide_attempt_count: int = 0,
        rag_retrieval: dict[str, Any] | None = None,
        raw_llm_output: dict[str, Any] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        effect_chain: list[dict[str, Any]] | None = None,
        a2a_chain: list[dict[str, Any]] | None = None,
        scene_pressure: str = "",
        choice_options: list[dict[str, Any]] | None = None,
        choice_illusion: bool = False,
        required_fact_recall: float = 1.0,
        missing_required_facts: list[str] | None = None,
        required_fact_sources: dict[str, int] | None = None,
        clue_source_visibility: dict[str, Any] | None = None,
        narration_validation: dict[str, Any] | None = None,
        final_narrative: str = "",
        key_node_advanced: bool = False,
        secondary_node_logged: bool = False,
        replan_triggered: bool = False,
        replan_reason: str = "",
        replan_mode: str = "",
        recovery_node_id: str = "",
        recovery_cost: dict[str, Any] | None = None,
        keeper_consequence: dict[str, Any] | None = None,
        narrative_keyframe: dict[str, Any] | None = None,
        keyframe_violations: list[dict[str, Any]] | None = None,
        ledger_audit: list[dict[str, Any]] | None = None,
        ledger_summary: dict[str, Any] | None = None,
        ending_reachability: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> TurnSnapshot:
        config = agent_config_for_room(room)
        rag_items = _rag_items(rag_retrieval)
        run_sheet = room.run_sheet_json or {}
        blueprint = run_sheet.get("blueprint")
        blueprint_info = (
            blueprint_summary(blueprint)
            if isinstance(blueprint, dict)
            else {}
        )
        blueprint_drift = (
            check_projection_drift(blueprint, run_sheet)
            if isinstance(blueprint, dict)
            else []
        )
        narrative_signal_state = evaluate_narrative_signals(
            run_sheet.get("narrative_signals"),
            run_sheet,
            dict(room.state_json or {}),
        )
        rag_usage = evaluate_rag_usage(
            rag_items,
            final_narrative,
            player_input,
            defer_semantic=bool(settings.rag_usage_semantic_deferred),
        )
        rag_used = rag_usage["used"]
        rag_log_id = (
            int(rag_retrieval.get("log_id") or 0)
            if isinstance(rag_retrieval, dict)
            else 0
        )
        if rag_log_id:
            try:
                from app.application.rag_log_service import update_usage

                update_usage(
                    session,
                    rag_log_id,
                    usage=rag_usage,
                    items=rag_items,
                )
            except Exception:  # noqa: BLE001 - 观测回写失败不阻断快照
                pass
        from app.domain.trace import current_trace_id

        payload = {
            "schema_version": 4,
            "rag_log_id": rag_log_id or None,
            "turn_id": turn_id,
            "trace_id": current_trace_id(),
            "entry_kind": entry_kind,
            "player_input": _clip(player_input, 2000),
            "intent_label": intent_label,
            "intent_source": intent_source,
            "intent_confidence": intent_confidence,
            "intent_signals": list(intent_signals or []),
            "intent_alternatives": list(intent_alternatives or [])[:3],
            "current_key_node": current_node or "",
            "candidate_next_nodes": list(candidate_next_nodes or []),
            "precondition_status": list(precondition_status or []),
            "routing_decision": routing_decision or {},
            "routing_reason": routing_reason,
            "guide_strategy": guide_strategy,
            "guide_attempt_count": int(guide_attempt_count or 0),
            # 原始命中数用于 RAG 断言；deduped 表示已被最近消息覆盖。
            "rag_hit_count": int(
                (rag_retrieval or {}).get("raw_count") or len(rag_items)
            ),
            "rag_deduped": int((rag_retrieval or {}).get("deduped") or 0),
            "rag_fallback": bool((rag_retrieval or {}).get("fallback")),
            "rag_recalled_items": rag_items,
            # 分源与贡献：哪一路命中、哪一条真正进入叙事。
            # 来源分布取检索阶段计数：即使条目随后被最近消息去重，也算命中。
            "rag_sources": dict(
                (rag_retrieval or {}).get("sources")
                or Counter(item.get("source") or "unknown" for item in rag_items)
            ),
            "rag_redacted": int(
                (rag_retrieval or {}).get("redacted")
                or sum(1 for item in rag_items if item.get("redacted"))
            ),
            "rag_injected_count": len(rag_items),
            "rag_deduped_count": int((rag_retrieval or {}).get("deduped") or 0),
            "rag_used_count": len(rag_used),
            "rag_used_seqs": [item.get("seq") for item in rag_used],
            "rag_used_sources": dict(
                Counter(item.get("source") or "unknown" for item in rag_used)
            ),
            "rag_lexical_used_count": int(rag_usage.get("lexical_count") or 0),
            "rag_semantic_used_count": int(rag_usage.get("semantic_count") or 0),
            "rag_used_match_types": list(rag_usage.get("match_types") or []),
            "rag_semantic_status": str(rag_usage.get("semantic_status") or ""),
            "rag_semantic_pending": bool(rag_usage.get("semantic_pending")),
            "rag_semantic_pending_count": int(
                rag_usage.get("semantic_pending_count") or 0
            ),
            "rag_semantic_threshold": rag_usage.get("semantic_threshold"),
            "rag_semantic_error": str(rag_usage.get("semantic_error") or ""),
            "raw_llm_output": {
                key: _clip(value, 6000) for key, value in (raw_llm_output or {}).items()
            },
            "tool_calls": list(tool_calls or [])[:20],
            # 裁决链：提议来源 → 原始提议 → 裁决结果 → 事件 ID。
            "effect_chain": list(effect_chain or [])[:20],
            # A2A 链：同步调用的请求/响应/反馈；异步任务看 a2a.* 事件。
            "a2a_chain": list(a2a_chain or [])[:20],
            "scene_pressure": str(scene_pressure or ""),
            "choice_options": list(choice_options or [])[:8],
            "choice_illusion": bool(choice_illusion),
            "required_fact_recall": round(float(required_fact_recall or 0.0), 3),
            "missing_required_facts": list(missing_required_facts or [])[:8],
            "required_fact_sources": dict(required_fact_sources or {}),
            "clue_source_visibility": dict(clue_source_visibility or {}),
            # 生成后硬检查：抽取到的断言、矛盾、是否拦截、可选语义审核结果。
            "narration_validation": narration_validation or {},
            "final_narrative": _clip(final_narrative, 8000),
            "final_narrative_chars": len(final_narrative or ""),
            "key_node_advanced": bool(key_node_advanced),
            "secondary_node_logged": bool(secondary_node_logged),
            "replan_triggered": bool(replan_triggered),
            "replan_reason": replan_reason,
            # recovery_node：恢复路径已物化为图节点；relaxed_edge：达到上限后的旧策略。
            "replan_mode": replan_mode,
            "recovery_node_id": recovery_node_id,
            "recovery_cost": recovery_cost or {},
            # CoC 守秘人契约与失败前进代价；其他模式 contract 为空。
            "keeper": {
                "contract": KEEPER_CONTRACT_ID if config.mode == "coc" else "",
                "failure_consequence": keeper_consequence or {},
            },
            "keyframe_version": int(
                (narrative_keyframe or {}).get("keyframe_version") or 0
            ),
            "narrative_keyframe": {
                "keyframe_version": int(
                    (narrative_keyframe or {}).get("keyframe_version") or 0
                ),
                "schema_version": str(
                    (narrative_keyframe or {}).get("schema_version") or ""
                ),
                "hash": str((narrative_keyframe or {}).get("keyframe_hash") or ""),
                "data": narrative_keyframe or {},
                "violations": list(keyframe_violations or [])[:20],
            },
            "ledger_summary": ledger_summary or {},
            "ledger_audit": list(ledger_audit or [])[:20],
            "story_blueprint": blueprint_info,
            "blueprint_projection_drift": blueprint_drift,
            "narrative_signals": narrative_signal_state,
            "ending_reachability_check": ending_reachability
            or graph_snapshot(room.run_sheet_json, current_node),
            "extra": extra or {},
        }
        row = TurnSnapshot(
            room_id=room.id,
            turn_id=turn_id[:32],
            mode="host_gm" if room.dm_mode else "ai_gm",
            ruleset_mode=config.mode,
            node_id=str(current_node or "")[:64],
            intent_label=intent_label[:32],
            payload_json=payload,
        )
        session.add(row)
        return row

    def list(
        self,
        session: Session,
        room_id: int,
        *,
        turn_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        backfill_pending_rag_semantics(session, room_id)
        statement = select(TurnSnapshot).where(TurnSnapshot.room_id == room_id)
        if turn_id:
            statement = statement.where(TurnSnapshot.turn_id == turn_id)
        rows = session.scalars(
            statement.order_by(TurnSnapshot.id.desc()).limit(max(1, min(limit, 500)))
        ).all()
        return [
            {
                "id": row.id,
                "turn_id": row.turn_id,
                "mode": row.mode,
                "ruleset_mode": row.ruleset_mode,
                "node_id": row.node_id,
                "intent_label": row.intent_label,
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "payload": row.payload_json or {},
            }
            for row in reversed(rows)
        ]
