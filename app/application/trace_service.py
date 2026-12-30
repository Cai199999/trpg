"""统一 Trace 只读观测（P1-4）：聚合事件/用量/快照/Runtime/RAG/任务。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from app.infrastructure.db.models import (
    AgentJob,
    AgentRun,
    Event,
    LlmBudgetAlert,
    LlmUsageRecord,
    RagRetrievalLog,
    Room,
    TurnSnapshot,
)
from app.infrastructure.db.session import db_session


def _iso(value: Any) -> str:
    return value.isoformat() if getattr(value, "isoformat", None) else str(value or "")


def trace_summary(
    *,
    room_id: int | None = None,
    trace_id: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """返回最近 trace 列表或指定 trace 的完整链路（只读）。"""
    trace_filter = str(trace_id or "").strip()
    max_items = max(1, min(int(limit or 50), 200))

    with db_session() as session:
        event_query = select(Event).order_by(Event.id.desc())
        if room_id is not None:
            event_query = event_query.where(Event.room_id == int(room_id))
        event_rows = list(session.scalars(event_query.limit(5000)).all())

        usage_query = select(LlmUsageRecord).order_by(LlmUsageRecord.id.desc())
        if room_id is not None:
            usage_query = usage_query.where(LlmUsageRecord.room_id == int(room_id))
        usage_rows = list(session.scalars(usage_query.limit(2000)).all())

        run_query = select(AgentRun).order_by(AgentRun.id.desc())
        if room_id is not None:
            run_query = run_query.where(AgentRun.room_id == int(room_id))
        run_rows = list(session.scalars(run_query.limit(400)).all())

        snapshot_query = select(TurnSnapshot).order_by(TurnSnapshot.id.desc())
        if room_id is not None:
            snapshot_query = snapshot_query.where(
                TurnSnapshot.room_id == int(room_id)
            )
        snapshot_rows = list(session.scalars(snapshot_query.limit(400)).all())

        rag_query = select(RagRetrievalLog).order_by(RagRetrievalLog.id.desc())
        if room_id is not None:
            rag_query = rag_query.where(RagRetrievalLog.room_id == int(room_id))
        if trace_filter:
            rag_query = rag_query.where(RagRetrievalLog.trace_id == trace_filter)
        rag_rows = list(session.scalars(rag_query.limit(400)).all())

        job_query = select(AgentJob).order_by(AgentJob.id.desc())
        if room_id is not None:
            job_query = job_query.where(AgentJob.room_id == int(room_id))
        job_rows = list(session.scalars(job_query.limit(400)).all())

        alert_query = select(LlmBudgetAlert).order_by(LlmBudgetAlert.id.desc())
        if room_id is not None:
            alert_query = alert_query.where(
                LlmBudgetAlert.room_id == int(room_id)
            )
        if trace_filter:
            alert_query = alert_query.where(
                LlmBudgetAlert.trace_id == trace_filter
            )
        alert_rows = list(session.scalars(alert_query.limit(400)).all())

    traces: dict[str, dict[str, Any]] = {}

    def _ensure(trace_key: str, *, room: int | None = None) -> dict[str, Any]:
        item = traces.setdefault(
            trace_key,
            {
                "trace_id": trace_key,
                "room_id": room,
                "events": [],
                "llm_calls": [],
                "agent_runs": [],
                "snapshots": [],
                "rag_logs": [],
                "agent_jobs": [],
                "a2a_events": [],
                "budget_alerts": [],
            },
        )
        if item.get("room_id") is None and room is not None:
            item["room_id"] = int(room)
        return item

    for row in event_rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        tid = str(payload.get("trace_id") or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(tid, room=int(row.room_id))
        entry = {
            "id": int(row.id),
            "room_id": int(row.room_id),
            "seq": int(row.seq),
            "type": str(row.type),
            "channel": str(row.channel),
            "visibility": str(row.visibility),
            "turn_id": str(payload.get("turn_id") or ""),
            "trace_id": tid,
            "created_at": _iso(row.created_at),
        }
        item["events"].append(entry)
        if str(row.type).startswith("a2a."):
            item["a2a_events"].append(
                {
                    **entry,
                    "request_id": str(payload.get("request_id") or ""),
                    "from_agent": str(payload.get("from_agent") or ""),
                    "to_agent": str(payload.get("to_agent") or ""),
                    "task": str(payload.get("task") or ""),
                }
            )

    for row in usage_rows:
        meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
        tid = str(meta.get("trace_id") or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(tid, room=int(row.room_id) if row.room_id else None)
        item["llm_calls"].append(
            {
                "id": int(row.id),
                "purpose": str(row.purpose or ""),
                "model": str(row.model or ""),
                "agent": str(meta.get("agent") or ""),
                "phase": str(meta.get("phase") or ""),
                "template_id": str(meta.get("template_id") or ""),
                "prompt_hash": str(meta.get("prompt_hash") or ""),
                "budget": dict(meta.get("budget") or {}),
                "budget_action": str(meta.get("budget_action") or ""),
                "total_tokens": int(row.total_tokens or 0),
                "cost_usd": round(float(row.cost_usd or 0.0), 6),
                "trace_id": tid,
                "created_at": _iso(row.created_at),
            }
        )

    for row in run_rows:
        state = row.state_json if isinstance(row.state_json, dict) else {}
        tid = str(state.get("trace_id") or "")
        if not tid:
            input_payload = row.input_json if isinstance(row.input_json, dict) else {}
            tid = str(input_payload.get("trace_id") or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(tid, room=int(row.room_id))
        item["agent_runs"].append(
            {
                "id": int(row.id),
                "turn_id": str(row.turn_id or ""),
                "status": str(row.status or ""),
                "current_node": str(row.current_node or ""),
                "state_version": int(row.state_version or 0),
                "trace_id": tid,
            }
        )

    for row in snapshot_rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        tid = str(payload.get("trace_id") or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(tid, room=int(row.room_id))
        item["snapshots"].append(
            {
                "id": int(row.id),
                "turn_id": str(row.turn_id or ""),
                "entry_kind": str(payload.get("entry_kind") or ""),
                "intent_label": str(payload.get("intent_label") or ""),
                "trace_id": tid,
            }
        )

    for row in rag_rows:
        tid = str(row.trace_id or "")
        if not tid:
            continue
        item = _ensure(tid, room=int(row.room_id))
        item["rag_logs"].append(
            {
                "id": int(row.id),
                "turn_id": str(row.turn_id or ""),
                "phase": str(row.phase or ""),
                "trace_id": tid,
            }
        )

    for alert in alert_rows:
        tid = str(alert.trace_id or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(
            tid, room=int(alert.room_id) if alert.room_id else None
        )
        payload = alert.payload_json if isinstance(alert.payload_json, dict) else {}
        item["budget_alerts"].append(
            {
                "alert_id": int(alert.id),
                "policy_id": alert.policy_id,
                "action": str(alert.action or ""),
                "enforcement": str(alert.enforcement or ""),
                "agent": str(alert.agent or ""),
                "phase": str(alert.phase or ""),
                "model": str(alert.model or ""),
                "spent_tokens": int(alert.spent_tokens or 0),
                "spent_cost_usd": round(float(alert.spent_cost_usd or 0.0), 6),
                "max_tokens": int(alert.max_tokens or 0),
                "max_cost_usd": round(float(alert.max_cost_usd or 0.0), 6),
                "trace_id": tid,
                "turn_id": str(alert.turn_id or ""),
                "hits": list(payload.get("hits") or []),
            }
        )

    for row in job_rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        tid = str(payload.get("trace_id") or "")
        if not tid:
            continue
        if trace_filter and tid != trace_filter:
            continue
        item = _ensure(tid, room=int(row.room_id))
        item["agent_jobs"].append(
            {
                "id": int(row.id),
                "kind": str(row.kind or ""),
                "status": str(row.status or ""),
                "trace_id": tid,
            }
        )

    if trace_filter and trace_filter not in traces:
        traces[trace_filter] = {
            "trace_id": trace_filter,
            "room_id": room_id,
            "events": [],
            "llm_calls": [],
            "agent_runs": [],
            "snapshots": [],
            "rag_logs": [],
            "agent_jobs": [],
            "a2a_events": [],
            "budget_alerts": [],
        }

    ordered = sorted(
        traces.values(),
        key=lambda item: max(
            [entry.get("created_at", "") for entry in item["events"]]
            + [entry.get("created_at", "") for entry in item["llm_calls"]]
            or [""]
        ),
        reverse=True,
    )[:max_items]
    for item in ordered:
        item["counts"] = {
            key: len(item[key])
            for key in (
                "events",
                "llm_calls",
                "agent_runs",
                "snapshots",
                "rag_logs",
                "agent_jobs",
                "a2a_events",
                "budget_alerts",
            )
        }
        item["total_tokens"] = sum(
            int(call.get("total_tokens") or 0) for call in item["llm_calls"]
        )
        item["cost_usd"] = round(
            sum(float(call.get("cost_usd") or 0.0) for call in item["llm_calls"]), 6
        )
        item["linked"] = bool(
            item["events"] or item["llm_calls"] or item["agent_runs"]
        )
    return {
        "schema_version": "trace.v1",
        "room_id": room_id,
        "trace_id": trace_filter,
        "trace_count": len(ordered),
        "traces": ordered,
    }
