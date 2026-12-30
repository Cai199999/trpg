"""RAG 检索结构化日志写入、查询、趋势统计、回放与清理（14.8A）。

- 只保存脱敏查询、哈希、事件 ID/元数据与各阶段计数；不保存候选原文/暗线秘密；
- 写入用 savepoint 兜底，观测失败不阻断对局事务；
- 不改变默认检索/生成行为：记录结果只在日志表与质量中台可见；
- 保留期由 `RAG_LOG_RETENTION_DAYS` 控制，`prune` 清理过期记录。
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.dynamic_branch import active_branch
from app.domain.errors import GameError
from app.domain.rag_log import (
    REPLAY_SCHEMA_VERSION,
    SCHEMA_VERSION,
    build_log_payload,
    build_usage_payload,
    evaluate_eval_set as evaluate_eval_set_domain,
    replay_log_payload,
)
from app.domain.story_chain import active_chain
from app.infrastructure.db.models import RagRetrievalLog, utcnow
from app.infrastructure.db.session import db_session


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _row_dict(
    row: RagRetrievalLog, *, include_payload: bool = False
) -> dict[str, Any]:
    data = {
        "id": row.id,
        "room_id": row.room_id,
        "turn_id": row.turn_id,
        "node_id": row.node_id,
        "chain_id": row.chain_id,
        "branch_id": row.branch_id,
        "trace_id": row.trace_id,
        "phase": row.phase,
        "scope": row.scope,
        "status": row.status,
        "query": row.query,
        "query_normalized": row.query_normalized,
        "query_hash": row.query_hash,
        "is_reference": bool(row.is_reference),
        "candidate_count": int(row.candidate_count or 0),
        "injected_count": int(row.injected_count or 0),
        "deduped_count": int(row.deduped_count or 0),
        "used_count": int(row.used_count or 0),
        "lexical_used_count": int(row.lexical_used_count or 0),
        "semantic_used_count": int(row.semantic_used_count or 0),
        "redacted_count": int(row.redacted_count or 0),
        "latency_ms": int(row.latency_ms or 0),
        "embedding_tokens": int(row.embedding_tokens or 0),
        "error": row.error,
        "created_at": _iso(row.created_at),
    }
    if include_payload:
        data["payload"] = copy.deepcopy(row.payload_json or {})
    return data


def _room_scope_fields(room: Any) -> dict[str, str]:
    state = (
        getattr(room, "state_json", None)
        if isinstance(getattr(room, "state_json", None), dict)
        else {}
    )
    chain = active_chain(state) or {}
    branch = active_branch(state) or {}
    return {
        "node_id": str(state.get("current_node_id") or ""),
        "chain_id": str(chain.get("chain_id") or ""),
        "branch_id": str(branch.get("branch_id") or ""),
    }


def record_rag_log(
    session: Session,
    *,
    room: Any,
    phase: str,
    scope: str,
    query: str,
    retrieval: dict[str, Any] | None,
    private_terms: list[str] | None = None,
    turn_id: str = "",
    trace_id: str = "",
    prompt_section: str = "retrieval",
    recent_messages: int = 0,
    evaluation: dict[str, Any] | None = None,
) -> int | None:
    """把一次 ContextService/检索结果写入 rag_retrieval_log，返回日志 ID。"""
    if not bool(settings.rag_log_enabled):
        return None
    room_id = int(getattr(room, "id", 0) or 0) or None
    scope_fields = _room_scope_fields(room)
    trace = str(trace_id or "").strip() or (
        f"room:{room_id}:turn:{turn_id or 'none'}:phase:{phase or 'action'}"
    )
    payload = build_log_payload(
        room_id=room_id,
        turn_id=turn_id,
        node_id=scope_fields["node_id"],
        chain_id=scope_fields["chain_id"],
        branch_id=scope_fields["branch_id"],
        trace_id=trace,
        phase=phase or "action",
        scope=scope or "gm",
        query=query,
        private_terms=private_terms or [],
        retrieval=retrieval,
        prompt_section=prompt_section,
        recent_messages=recent_messages,
        evaluation=evaluation,
    )
    row = RagRetrievalLog(
        room_id=room_id,
        turn_id=str(payload.get("turn_id") or "")[:32],
        node_id=str(payload.get("node_id") or "")[:64],
        chain_id=str(payload.get("chain_id") or "")[:64],
        branch_id=str(payload.get("branch_id") or "")[:64],
        trace_id=str(payload.get("trace_id") or "")[:80],
        phase=str(payload.get("phase") or "")[:24],
        scope=str(payload.get("scope") or "gm")[:16],
        status="error" if payload.get("error") else "ok",
        query=str(payload.get("query") or "")[:1000],
        query_normalized=str(payload.get("query_normalized") or "")[:1000],
        query_hash=str(payload.get("query_hash") or "")[:64],
        is_reference=bool((payload.get("reference") or {}).get("is_reference")),
        candidate_count=int((payload.get("counts") or {}).get("candidates") or 0),
        injected_count=int((payload.get("counts") or {}).get("injected") or 0),
        deduped_count=int((payload.get("counts") or {}).get("deduped") or 0),
        used_count=int((payload.get("counts") or {}).get("used") or 0),
        lexical_used_count=int(
            (payload.get("counts") or {}).get("lexical_used") or 0
        ),
        semantic_used_count=int(
            (payload.get("counts") or {}).get("semantic_used") or 0
        ),
        redacted_count=int(
            (payload.get("redaction") or {}).get("total_count") or 0
        ),
        latency_ms=int(round(float(payload.get("latency_ms") or 0))),
        embedding_tokens=int(
            (payload.get("embedding") or {}).get("tokens") or 0
        ),
        error=str(payload.get("error") or "")[:300],
        payload_json=payload,
        created_at=utcnow(),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except Exception:  # noqa: BLE001 - 观测日志失败不阻断对局
        return None
    return int(row.id)


def update_usage(
    session: Session,
    log_id: int | None,
    *,
    usage: dict[str, Any] | None,
    items: list[dict[str, Any]] | None = None,
) -> bool:
    """把模型使用判定回写到对应检索日志（由 TurnSnapshot/debug 流程调用）。"""
    if not log_id or not isinstance(usage, dict):
        return False
    try:
        with session.begin_nested():
            row = session.get(RagRetrievalLog, int(log_id))
            if row is None:
                return False
            payload = copy.deepcopy(row.payload_json or {})
            injection = (
                payload.get("injection")
                if isinstance(payload.get("injection"), dict)
                else {}
            )
            injected_seqs = list(injection.get("seqs") or [])
            usage_payload = build_usage_payload(usage, injected_seqs)
            payload["usage"] = usage_payload
            counts = dict(payload.get("counts") or {})
            counts["used"] = usage_payload["used_count"]
            counts["lexical_used"] = usage_payload["lexical_count"]
            counts["semantic_used"] = usage_payload["semantic_count"]
            payload["counts"] = counts
            row.payload_json = payload
            row.used_count = int(usage_payload["used_count"])
            row.lexical_used_count = int(usage_payload["lexical_count"])
            row.semantic_used_count = int(usage_payload["semantic_count"])
            row.status = "error" if row.error else "ok"
    except Exception:  # noqa: BLE001 - 观测回写失败不阻断主流程
        return False
    return True


def get_log(log_id: int) -> dict[str, Any] | None:
    with db_session() as session:
        row = session.get(RagRetrievalLog, int(log_id))
        return _row_dict(row, include_payload=True) if row is not None else None


def list_logs(
    *,
    room_id: int | None = None,
    turn_id: str = "",
    phase: str = "",
    scope: str = "",
    node_id: str = "",
    chain_id: str = "",
    status: str = "",
    window_days: int | None = None,
    limit: int = 50,
    offset: int = 0,
    include_payload: bool = False,
) -> list[dict[str, Any]]:
    with db_session() as session:
        query = select(RagRetrievalLog).order_by(RagRetrievalLog.id.desc())
        if room_id is not None:
            query = query.where(RagRetrievalLog.room_id == int(room_id))
        if turn_id:
            query = query.where(RagRetrievalLog.turn_id == str(turn_id)[:32])
        if phase:
            query = query.where(RagRetrievalLog.phase == str(phase)[:24])
        if scope:
            query = query.where(RagRetrievalLog.scope == str(scope)[:16])
        if node_id:
            query = query.where(RagRetrievalLog.node_id == str(node_id)[:64])
        if chain_id:
            query = query.where(RagRetrievalLog.chain_id == str(chain_id)[:64])
        if status:
            query = query.where(RagRetrievalLog.status == str(status)[:16])
        if window_days is not None and int(window_days) > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
            query = query.where(RagRetrievalLog.created_at >= cutoff)
        rows = list(
            session.scalars(
                query.offset(max(0, int(offset)))
                .limit(max(1, min(int(limit), 500)))
            ).all()
        )
        return [
            _row_dict(row, include_payload=include_payload) for row in rows
        ]


def _rows_summary(rows: list[RagRetrievalLog], *, window_days: int | None) -> dict[str, Any]:
    if window_days is not None and int(window_days) > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
        filtered: list[RagRetrievalLog] = []
        for row in rows:
            created = _as_utc(row.created_at)
            if created is not None and created >= cutoff:
                filtered.append(row)
        rows = filtered
    total = len(rows)
    errors = 0
    hit_logs = 0
    injected_logs = 0
    used_logs = 0
    inserted_total = 0
    used_total = 0
    deduped_total = 0
    redacted_total = 0
    embedding_tokens_total = 0
    reference_logs = 0
    reference_used = 0
    latencies: list[float] = []
    by_phase: dict[str, dict[str, int]] = {}
    by_scope: dict[str, dict[str, int]] = {}
    by_day: dict[str, dict[str, Any]] = {}
    by_source: dict[str, int] = {}
    semantic_status: dict[str, int] = {}
    for row in rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        if row.status == "error":
            errors += 1
        candidates = int(row.candidate_count or 0)
        injected = int(row.injected_count or 0)
        used = int(row.used_count or 0)
        inserted_total += injected
        used_total += used
        deduped_total += int(row.deduped_count or 0)
        redacted_total += int(row.redacted_count or 0)
        embedding_tokens_total += int(row.embedding_tokens or 0)
        if candidates > 0:
            hit_logs += 1
        if injected > 0:
            injected_logs += 1
        if used > 0:
            used_logs += 1
        if row.is_reference:
            reference_logs += 1
            if used > 0:
                reference_used += 1
        if int(row.latency_ms or 0) > 0:
            latencies.append(float(row.latency_ms))
        phase = str(row.phase or "unknown")
        scope = str(row.scope or "unknown")
        for bucket_map, key in ((by_phase, phase), (by_scope, scope)):
            bucket = bucket_map.setdefault(
                key,
                {"total": 0, "hit": 0, "injected": 0, "used": 0},
            )
            bucket["total"] += 1
            if candidates > 0:
                bucket["hit"] += 1
            if injected > 0:
                bucket["injected"] += 1
            if used > 0:
                bucket["used"] += 1
        created = _as_utc(row.created_at)
        day = created.date().isoformat() if created is not None else "unknown"
        day_bucket = by_day.setdefault(
            day,
            {"date": day, "total": 0, "hit": 0, "injected": 0, "used": 0, "errors": 0},
        )
        day_bucket["total"] += 1
        if candidates > 0:
            day_bucket["hit"] += 1
        if injected > 0:
            day_bucket["injected"] += 1
        if used > 0:
            day_bucket["used"] += 1
        if row.status == "error":
            day_bucket["errors"] += 1
        for item in payload.get("candidates") or []:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source") or "unknown")
            by_source[source] = by_source.get(source, 0) + 1
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        sem_status = str(usage.get("semantic_status") or "")
        if sem_status:
            semantic_status[sem_status] = semantic_status.get(sem_status, 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "window_days": int(window_days) if window_days else None,
        "total": total,
        "ok": total - errors,
        "errors": errors,
        "hit_logs": hit_logs,
        "hit_zero_count": total - hit_logs,
        "injected_logs": injected_logs,
        "injected_zero_count": total - injected_logs,
        "used_logs": used_logs,
        "used_zero_count": total - used_logs,
        "hit_rate": round(hit_logs / total, 3) if total else 0.0,
        "injection_rate": round(injected_logs / total, 3) if total else 0.0,
        "usage_rate": round(used_logs / total, 3) if total else 0.0,
        "injected_total": inserted_total,
        "used_total": used_total,
        "used_to_injected_rate": (
            round(used_total / inserted_total, 3) if inserted_total else 0.0
        ),
        "deduped_total": deduped_total,
        "redacted_total": redacted_total,
        "embedding_tokens_total": embedding_tokens_total,
        "reference_logs": reference_logs,
        "reference_used": reference_used,
        "reference_usage_rate": (
            round(reference_used / reference_logs, 3) if reference_logs else 0.0
        ),
        "average_latency_ms": (
            round(sum(latencies) / len(latencies), 1) if latencies else None
        ),
        "by_phase": by_phase,
        "by_scope": by_scope,
        "by_source": dict(sorted(by_source.items())),
        "semantic_status": semantic_status,
        "by_day": [by_day[day] for day in sorted(by_day)],
        "retention_days": int(settings.rag_log_retention_days),
        "latest": _row_dict(rows[0]) if rows else None,
    }


def summary(*, window_days: int | None = 30, room_id: int | None = None) -> dict[str, Any]:
    with db_session() as session:
        query = select(RagRetrievalLog).order_by(RagRetrievalLog.id.desc())
        if room_id is not None:
            query = query.where(RagRetrievalLog.room_id == int(room_id))
        rows = list(session.scalars(query).all())
    return _rows_summary(rows, window_days=window_days)


def replay_log(
    log_id: int,
    *,
    expected_seqs: list[int] | None = None,
    top_k: int | None = None,
) -> dict[str, Any]:
    log = get_log(log_id)
    if log is None:
        raise GameError("RAG_LOG_NOT_FOUND", "检索日志不存在", 404)
    payload = log.get("payload") if isinstance(log.get("payload"), dict) else {}
    replay = replay_log_payload(
        payload, expected_seqs=expected_seqs, top_k=top_k
    )
    replay["log_id"] = int(log_id)
    replay["schema_version"] = REPLAY_SCHEMA_VERSION
    return replay


def replay_payload(
    payload: dict[str, Any],
    *,
    expected_seqs: list[int] | None = None,
    top_k: int | None = None,
    log_id: int | None = None,
) -> dict[str, Any]:
    replay = replay_log_payload(
        payload, expected_seqs=expected_seqs, top_k=top_k
    )
    if log_id is not None:
        replay["log_id"] = int(log_id)
    return replay


def evaluate_eval_set(
    eval_set: dict[str, Any],
    logs: list[dict[str, Any]] | None = None,
    *,
    room_id: int | None = None,
    limit: int = 500,
    default_top_k: int = 10,
) -> dict[str, Any]:
    if logs is None:
        logs = list_logs(
            room_id=room_id,
            limit=limit,
            include_payload=True,
        )
    return evaluate_eval_set_domain(
        eval_set, logs, default_top_k=default_top_k
    )


def prune(*, older_than_days: int | None = None) -> int:
    days = int(
        older_than_days
        if older_than_days is not None
        else settings.rag_log_retention_days
    )
    days = max(1, days)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    with db_session() as session:
        result = session.execute(
            delete(RagRetrievalLog).where(RagRetrievalLog.created_at < cutoff)
        )
        return int(result.rowcount or 0)
