"""统一 LLM / Embedding token 用量账本。

设计：
- 所有真实模型调用（GM、故事生成/一致性/评测、角色/道具/暗线/AI 玩家、标题、
  embedding 等）通过 ``record_llm_usage`` 写入 ``llm_usage_record``，便于按来源、
  模型、房间或回归运行汇总 token 与估算成本；
- 记录是“尽力而为”的旁路观测：写库失败不能影响业务调用本身；
- 若当前线程已有打开的 ``db_session``，记录先进入线程本地缓冲，在会话提交前
  并入同一事务，减少额外写连接开销；无会话时直接落库；
- 上下文（如回归运行/用例/样本）用 ContextVar 传递，供深层调用自动携带。
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import settings

logger = logging.getLogger(__name__)

_USAGE_CONTEXT: ContextVar[dict[str, Any]] = ContextVar(
    "llm_usage_context", default={}
)
_PENDING_STATE = threading.local()


def _pending_records() -> list[dict[str, Any]]:
    pending = getattr(_PENDING_STATE, "records", None)
    if pending is None:
        pending = []
        _PENDING_STATE.records = pending
    return pending


def _drain_pending_records() -> list[dict[str, Any]]:
    pending = _pending_records()
    records = list(pending)
    pending.clear()
    return records


def current_llm_usage_context() -> dict[str, Any]:
    return dict(_USAGE_CONTEXT.get() or {})


@contextmanager
def llm_usage_context(
    *,
    ref_type: str | None = None,
    ref_id: str | None = None,
    room_id: int | None = None,
    profile_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """在调用栈内附加用量归属上下文（可嵌套，内层 metadata 覆盖外层同名键）。"""
    current = current_llm_usage_context()
    updated = dict(current)
    if ref_type is not None:
        updated["ref_type"] = str(ref_type)
    if ref_id is not None:
        updated["ref_id"] = str(ref_id)
    if room_id is not None:
        updated["room_id"] = int(room_id)
    if profile_id is not None:
        updated["profile_id"] = int(profile_id)
    merged_metadata = dict(current.get("metadata") or {})
    if metadata:
        merged_metadata.update(
            {key: value for key, value in metadata.items() if value is not None}
        )
    updated["metadata"] = merged_metadata
    token = _USAGE_CONTEXT.set(updated)
    try:
        yield updated
    finally:
        _USAGE_CONTEXT.reset(token)


def reset_llm_usage_context() -> None:
    _USAGE_CONTEXT.set({})


def _int_value(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def normalize_llm_usage(
    usage: dict[str, Any] | None,
    *,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
) -> dict[str, Any]:
    """把 OpenAI 兼容 / embedding 响应里的 usage 统一成账本字段并估算成本。"""
    raw = usage if isinstance(usage, dict) else {}
    prompt = _int_value(
        raw.get("prompt_tokens")
        if raw.get("prompt_tokens") is not None
        else raw.get("input_tokens")
    )
    completion = _int_value(
        raw.get("completion_tokens")
        if raw.get("completion_tokens") is not None
        else raw.get("output_tokens")
    )
    total = _int_value(raw.get("total_tokens"))
    if prompt_tokens is not None:
        prompt = _int_value(prompt_tokens)
    if completion_tokens is not None:
        completion = _int_value(completion_tokens)
    if total_tokens is not None:
        total = _int_value(total_tokens)
    if not total:
        total = prompt + completion
    if not prompt and not completion and total:
        # embedding 接口常只回 total_tokens，按输入 token 计费。
        prompt = total
    reasoning = _int_value(raw.get("reasoning_tokens"))
    if not reasoning:
        for nested_key in ("completion_tokens_details", "output_tokens_details"):
            nested = raw.get(nested_key)
            if isinstance(nested, dict):
                reasoning = _int_value(nested.get("reasoning_tokens"))
                if reasoning:
                    break
    cost = (
        prompt / 1_000_000 * float(settings.llm_input_price_per_m_tokens or 0.0)
        + completion / 1_000_000 * float(settings.llm_output_price_per_m_tokens or 0.0)
    )
    if total < prompt + completion:
        total = prompt + completion
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "reasoning_tokens": reasoning,
        "cost_usd": round(cost, 6),
    }


def record_llm_usage(
    *,
    purpose: str,
    model: str = "",
    usage: dict[str, Any] | None = None,
    provider: str = "openai_compatible",
    room_id: int | None = None,
    profile_id: int | None = None,
    ref_type: str | None = None,
    ref_id: str | None = None,
    latency_ms: float = 0.0,
    metadata: dict[str, Any] | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
) -> dict[str, Any] | None:
    """记录一次模型调用用量；无 token 信息（如 mock）时跳过。"""
    normalized = normalize_llm_usage(
        usage,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
    )
    if not (
        normalized["prompt_tokens"]
        or normalized["completion_tokens"]
        or normalized["total_tokens"]
    ):
        return None
    context = current_llm_usage_context()
    from app.domain.trace import current_trace_context

    trace = current_trace_context()
    merged_metadata = dict(context.get("metadata") or {})
    if trace is not None and trace.trace_id:
        merged_metadata.setdefault("trace_id", trace.trace_id)
        if trace.turn_id:
            merged_metadata.setdefault("turn_id", trace.turn_id)
    if metadata:
        merged_metadata.update(
            {key: value for key, value in metadata.items() if value is not None}
        )
    if trace is not None and trace.turn_id:
        merged_metadata.setdefault("turn_id", trace.turn_id)
    if isinstance(usage, dict) and usage:
        merged_metadata["raw_usage"] = {
            key: value
            for key, value in usage.items()
            if isinstance(value, (int, float, str, bool, dict, list)) or value is None
        }
    resolved_ref_type = (
        str(ref_type) if ref_type is not None else str(context.get("ref_type") or "")
    )
    resolved_ref_id = (
        str(ref_id) if ref_id is not None else str(context.get("ref_id") or "")
    )
    resolved_room_id = (
        room_id
        if room_id is not None
        else context.get("room_id")
        if context.get("room_id") is not None
        else (trace.room_id if trace is not None else None)
    )
    resolved_profile_id = (
        profile_id
        if profile_id is not None
        else context.get("profile_id")
        if context.get("profile_id") is not None
        else (trace.profile_id if trace is not None else None)
    )
    record = {
        "provider": str(provider or "openai_compatible")[:32],
        "purpose": str(purpose or "")[:80],
        "model": str(model or "")[:120],
        "room_id": resolved_room_id,
        "profile_id": resolved_profile_id,
        "ref_type": resolved_ref_type[:48],
        "ref_id": resolved_ref_id[:80],
        "prompt_tokens": normalized["prompt_tokens"],
        "completion_tokens": normalized["completion_tokens"],
        "total_tokens": normalized["total_tokens"],
        "reasoning_tokens": normalized["reasoning_tokens"],
        "cost_usd": normalized["cost_usd"],
        "latency_ms": max(0, int(round(float(latency_ms or 0.0)))),
        "metadata_json": merged_metadata,
        "created_at": datetime.now(timezone.utc),
    }
    _pending_records().append(record)
    from app.infrastructure.db.session import db_session_depth

    if db_session_depth() <= 0:
        flush_pending_llm_usage()
    return record


def attach_pending_llm_usage(session: Any) -> int:
    """把当前线程缓冲的用量记录并入已有会话（由 db_session 提交前调用）。

    用保存点包裹：即使账本写入异常也只回滚保存点，不破坏业务事务。
    """
    records = _drain_pending_records()
    if not records:
        return 0
    from app.infrastructure.db.models import LlmUsageRecord

    try:
        with session.begin_nested():
            for record in records:
                session.add(LlmUsageRecord(**record))
        return len(records)
    except Exception as exc:  # noqa: BLE001 - 观测旁路不得影响业务事务
        logger.warning("llm_usage_record 并入会话失败（已忽略）：%s", exc)
        return 0


def flush_pending_llm_usage() -> int:
    """无活跃会话时，用独立会话把缓冲中的用量记录写入数据库。"""
    from app.infrastructure.db.session import SessionLocal, db_session_depth

    if db_session_depth() > 0:
        # 有外层会话时留给 db_session 提交前合并，避免嵌套写锁。
        return 0
    records = _drain_pending_records()
    if not records:
        return 0
    from app.infrastructure.db.models import LlmUsageRecord

    try:
        with SessionLocal() as session:
            for record in records:
                session.add(LlmUsageRecord(**record))
            session.commit()
        return len(records)
    except Exception as exc:  # noqa: BLE001 - 观测旁路不得影响业务
        logger.warning("llm_usage_record 写入失败（已忽略）：%s", exc)
        return 0


def _bucket() -> dict[str, Any]:
    return {
        "records": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "reasoning_tokens": 0,
        "cost_usd": 0.0,
        "latency_ms_total": 0,
    }


def _add_to_bucket(bucket: dict[str, Any], row: Any) -> None:
    bucket["records"] += 1
    bucket["prompt_tokens"] += int(row.prompt_tokens or 0)
    bucket["completion_tokens"] += int(row.completion_tokens or 0)
    bucket["total_tokens"] += int(row.total_tokens or 0)
    bucket["reasoning_tokens"] += int(row.reasoning_tokens or 0)
    bucket["cost_usd"] = round(
        float(bucket["cost_usd"]) + float(row.cost_usd or 0.0), 6
    )
    bucket["latency_ms_total"] += int(row.latency_ms or 0)


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    payload = dict(bucket)
    records = int(payload.get("records") or 0)
    payload["cost_usd"] = round(float(payload.get("cost_usd") or 0.0), 6)
    payload["avg_latency_ms"] = (
        round(float(payload.get("latency_ms_total") or 0.0) / records, 1)
        if records
        else 0.0
    )
    return payload


def _row_matches_metadata(row: Any, metadata_filter: dict[str, Any] | None) -> bool:
    if not metadata_filter:
        return True
    meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
    for key, expected in metadata_filter.items():
        if meta.get(key) != expected:
            return False
    return True


def summarize_llm_usage(
    *,
    ref_type: str = "",
    ref_id: str = "",
    purpose: str = "",
    provider: str = "",
    model: str = "",
    room_id: int | None = None,
    since: datetime | None = None,
    metadata_filter: dict[str, Any] | None = None,
    limit: int = 5000,
) -> dict[str, Any]:
    """按过滤条件汇总账本；总量 + 按用途/模型/来源分桶。"""
    from sqlalchemy import select

    from app.infrastructure.db.models import LlmUsageRecord
    from app.infrastructure.db.session import db_session

    flush_pending_llm_usage()
    with db_session() as session:
        query = select(LlmUsageRecord).order_by(LlmUsageRecord.id)
        if ref_type:
            query = query.where(LlmUsageRecord.ref_type == ref_type)
        if ref_id:
            query = query.where(LlmUsageRecord.ref_id == ref_id)
        if purpose:
            query = query.where(LlmUsageRecord.purpose == purpose)
        if provider:
            query = query.where(LlmUsageRecord.provider == provider)
        if model:
            query = query.where(LlmUsageRecord.model == model)
        if room_id is not None:
            query = query.where(LlmUsageRecord.room_id == int(room_id))
        if since is not None:
            query = query.where(LlmUsageRecord.created_at >= since)
        rows = [
            row
            for row in session.scalars(query.limit(max(1, int(limit)))).all()
            if _row_matches_metadata(row, metadata_filter)
        ]
    totals = _bucket()
    by_purpose: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    by_provider: dict[str, dict[str, Any]] = {}
    by_ref: dict[str, dict[str, Any]] = {}
    for row in rows:
        _add_to_bucket(totals, row)
        _add_to_bucket(by_purpose.setdefault(row.purpose or "unknown", _bucket()), row)
        _add_to_bucket(by_model.setdefault(row.model or "unknown", _bucket()), row)
        _add_to_bucket(
            by_provider.setdefault(row.provider or "unknown", _bucket()), row
        )
        ref_key = (
            f"{row.ref_type}:{row.ref_id}"
            if row.ref_type or row.ref_id
            else "unscoped"
        )
        _add_to_bucket(by_ref.setdefault(ref_key, _bucket()), row)
    return {
        "records": totals["records"],
        **_finalize_bucket(totals),
        "by_purpose": {
            key: _finalize_bucket(value) for key, value in sorted(by_purpose.items())
        },
        "by_model": {
            key: _finalize_bucket(value) for key, value in sorted(by_model.items())
        },
        "by_provider": {
            key: _finalize_bucket(value) for key, value in sorted(by_provider.items())
        },
        "by_ref": {
            key: _finalize_bucket(value) for key, value in sorted(by_ref.items())
        },
    }


def list_llm_usage_records(
    *,
    ref_type: str = "",
    ref_id: str = "",
    purpose: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    """列出最近的用量明细（默认按 id 倒序）。"""
    from sqlalchemy import select

    from app.infrastructure.db.models import LlmUsageRecord
    from app.infrastructure.db.session import db_session

    flush_pending_llm_usage()
    with db_session() as session:
        query = select(LlmUsageRecord).order_by(LlmUsageRecord.id.desc())
        if ref_type:
            query = query.where(LlmUsageRecord.ref_type == ref_type)
        if ref_id:
            query = query.where(LlmUsageRecord.ref_id == ref_id)
        if purpose:
            query = query.where(LlmUsageRecord.purpose == purpose)
        rows = session.scalars(query.limit(max(1, min(1000, int(limit))))).all()
    return [
        {
            "id": row.id,
            "provider": row.provider,
            "purpose": row.purpose,
            "model": row.model,
            "room_id": row.room_id,
            "profile_id": row.profile_id,
            "ref_type": row.ref_type,
            "ref_id": row.ref_id,
            "prompt_tokens": row.prompt_tokens,
            "completion_tokens": row.completion_tokens,
            "total_tokens": row.total_tokens,
            "reasoning_tokens": row.reasoning_tokens,
            "cost_usd": round(float(row.cost_usd or 0.0), 6),
            "latency_ms": row.latency_ms,
            "metadata": dict(row.metadata_json or {}),
            "created_at": row.created_at.isoformat() if row.created_at else "",
        }
        for row in rows
    ]


def prompt_usage_summary(
    *,
    room_id: int | None = None,
    purpose: str = "",
    agent: str = "",
    template_id: str = "",
    limit: int = 5000,
) -> dict[str, Any]:
    """P1-3：按 prompt 模板/版本/hash/agent/phase/model/budget 汇总用量归因。

    数据来自 llm_usage_record.metadata_json 中的 Prompt 审计元数据（真实模型调用
    由 OpenAI 兼容客户端与故事生成调用统一写入）。
    """
    from sqlalchemy import select

    from app.infrastructure.db.models import LlmUsageRecord
    from app.infrastructure.db.session import db_session

    flush_pending_llm_usage()
    with db_session() as session:
        query = select(LlmUsageRecord).order_by(LlmUsageRecord.id.desc())
        if room_id is not None:
            query = query.where(LlmUsageRecord.room_id == int(room_id))
        if purpose:
            query = query.where(LlmUsageRecord.purpose == str(purpose)[:80])
        rows = list(session.scalars(query.limit(max(1, min(int(limit), 10000)))).all())

    def _bucket() -> dict[str, Any]:
        return {
            "records": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms_total": 0,
            "prompt_hashes": set(),
        }

    def _add(bucket: dict[str, Any], row: Any, meta: dict[str, Any]) -> None:
        bucket["records"] += 1
        bucket["prompt_tokens"] += int(row.prompt_tokens or 0)
        bucket["completion_tokens"] += int(row.completion_tokens or 0)
        bucket["total_tokens"] += int(row.total_tokens or 0)
        bucket["cost_usd"] = round(
            float(bucket["cost_usd"]) + float(row.cost_usd or 0.0), 6
        )
        bucket["latency_ms_total"] += int(row.latency_ms or 0)
        prompt_hash = str(meta.get("prompt_hash") or "")
        if prompt_hash:
            bucket["prompt_hashes"].add(prompt_hash)

    def _finalize(bucket: dict[str, Any]) -> dict[str, Any]:
        records = int(bucket["records"] or 0)
        return {
            "records": records,
            "prompt_tokens": int(bucket["prompt_tokens"]),
            "completion_tokens": int(bucket["completion_tokens"]),
            "total_tokens": int(bucket["total_tokens"]),
            "cost_usd": round(float(bucket["cost_usd"]), 6),
            "avg_latency_ms": (
                round(float(bucket["latency_ms_total"]) / records, 1)
                if records
                else 0.0
            ),
            "unique_prompt_hashes": len(bucket["prompt_hashes"]),
        }

    totals = _bucket()
    by_agent_phase: dict[str, dict[str, Any]] = {}
    by_template: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    records_out: list[dict[str, Any]] = []
    for row in rows:
        meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
        if not (meta.get("template_id") or meta.get("prompt_hash")):
            continue
        row_agent = str(meta.get("agent") or "")
        row_phase = str(meta.get("phase") or "")
        row_template = str(meta.get("template_id") or "")
        if agent and row_agent != agent:
            continue
        if template_id and row_template != template_id:
            continue
        _add(totals, row, meta)
        agent_phase_key = f"{row_agent or 'unknown'}:{row_phase or 'unknown'}"
        _add(
            by_agent_phase.setdefault(agent_phase_key, _bucket()),
            row,
            meta,
        )
        template_key = (
            f"{row_template or 'unknown'}@"
            f"{str(meta.get('template_version') or '')}#"
            f"{str(meta.get('template_hash') or '')[:12]}"
        )
        _add(by_template.setdefault(template_key, _bucket()), row, meta)
        _add(by_model.setdefault(str(row.model or "unknown"), _bucket()), row, meta)
        if len(records_out) < 100:
            records_out.append(
                {
                    "id": int(row.id),
                    "purpose": row.purpose,
                    "model": row.model,
                    "room_id": row.room_id,
                    "agent": row_agent,
                    "phase": row_phase,
                    "template_id": row_template,
                    "template_version": str(meta.get("template_version") or ""),
                    "template_hash": str(meta.get("template_hash") or ""),
                    "prompt_hash": str(meta.get("prompt_hash") or ""),
                    "budget": dict(meta.get("budget") or {}),
                    "prompt_tokens": int(row.prompt_tokens or 0),
                    "completion_tokens": int(row.completion_tokens or 0),
                    "total_tokens": int(row.total_tokens or 0),
                    "cost_usd": round(float(row.cost_usd or 0.0), 6),
                    "latency_ms": int(row.latency_ms or 0),
                    "created_at": (
                        row.created_at.isoformat() if row.created_at else ""
                    ),
                }
            )
    return {
        "schema_version": "prompt_usage.v1",
        "filters": {
            "room_id": room_id,
            "purpose": purpose,
            "agent": agent,
            "template_id": template_id,
        },
        "summary": _finalize(totals),
        "by_agent_phase": {
            key: _finalize(value) for key, value in sorted(by_agent_phase.items())
        },
        "by_template": {
            key: _finalize(value) for key, value in sorted(by_template.items())
        },
        "by_model": {key: _finalize(value) for key, value in sorted(by_model.items())},
        "records": records_out,
    }
