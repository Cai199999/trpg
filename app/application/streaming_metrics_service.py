"""首字输出速度（first token latency）指标平台聚合。

- 读取 TurnSnapshot 中 action 回合的 extra.phase_timings_ms；
- 区分玩家视角 first_token_ms（含 plan/工具等待）与叙事模型 narrate_first_token_ms；
- 返回 avg/p50/p95/max、流式比例、目标达标率与按日趋势；
- 只读观测，不参与对局判定。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.config import settings
from app.domain.llmops import (
    first_token_timings_from_snapshots,
    summarize_first_token_timings,
)
from app.infrastructure.db.models import TurnSnapshot
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "first_token_metrics.v1"


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _timing_of(payload: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    entry_kind = str(payload.get("entry_kind") or "").strip()
    if entry_kind and entry_kind != "action":
        return None
    extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
    timings = extra.get("phase_timings_ms")
    if not isinstance(timings, dict):
        timings = payload.get("phase_timings_ms")
    return timings if isinstance(timings, dict) else None


def _recent_item(row: TurnSnapshot, payload: dict[str, Any]) -> dict[str, Any] | None:
    timing = _timing_of(payload)
    if timing is None or timing.get("first_token_ms") is None:
        return None
    return {
        "snapshot_id": int(row.id),
        "room_id": int(row.room_id),
        "turn_id": str(row.turn_id or ""),
        "mode": str(timing.get("first_token_mode") or "buffered"),
        "first_token_ms": timing.get("first_token_ms"),
        "narrate_first_token_ms": timing.get("narrate_first_token_ms"),
        "plan_ms": timing.get("plan_ms"),
        "narrate_ms": timing.get("narrate_ms"),
        "total_ms": timing.get("total_ms"),
        "created_at": (
            _as_utc(row.created_at).isoformat(timespec="seconds")
            if _as_utc(row.created_at) is not None
            else None
        ),
    }


def summarize_first_token_metrics(
    *,
    room_id: int | None = None,
    window_days: int | None = None,
    limit: int = 500,
    recent_limit: int = 20,
) -> dict[str, Any]:
    query = select(TurnSnapshot).order_by(TurnSnapshot.id.desc())
    if room_id is not None:
        query = query.where(TurnSnapshot.room_id == int(room_id))
    if window_days is not None and int(window_days) > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
        query = query.where(TurnSnapshot.created_at >= cutoff)
    with db_session() as session:
        rows = list(
            session.scalars(query.limit(max(1, min(int(limit), 5000)))).all()
        )
    payloads = [
        row.payload_json if isinstance(row.payload_json, dict) else {}
        for row in reversed(rows)
    ]
    timings = first_token_timings_from_snapshots(payloads)
    summary = summarize_first_token_timings(
        timings,
        target_ms=settings.first_token_target_ms,
    )
    recent: list[dict[str, Any]] = []
    for row in rows:
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        item = _recent_item(row, payload)
        if item is not None:
            recent.append(item)
        if len(recent) >= max(1, int(recent_limit)):
            break
    by_day: dict[str, dict[str, Any]] = {}
    for row in reversed(rows):
        payload = row.payload_json if isinstance(row.payload_json, dict) else {}
        timing = _timing_of(payload)
        if not timing or timing.get("first_token_ms") is None:
            continue
        created = _as_utc(row.created_at)
        day = created.date().isoformat() if created else "unknown"
        bucket = by_day.setdefault(day, {"date": day, "timings": []})
        bucket["timings"].append(timing)
    daily = []
    for day in sorted(by_day):
        day_summary = summarize_first_token_timings(
            by_day[day]["timings"],
            target_ms=settings.first_token_target_ms,
        )
        daily.append(
            {
                "date": day,
                "samples": day_summary["samples"],
                "first_token_ms_avg": day_summary["avg_ms"],
                "first_token_ms_p95": day_summary["p95_ms"],
                "first_token_streamed_rate": day_summary["streamed_rate"],
                "within_target_rate": day_summary["within_target_rate"],
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "room_id": int(room_id) if room_id is not None else None,
        "window_days": int(window_days) if window_days else None,
        "scanned_snapshots": len(rows),
        "summary": summary,
        "by_day": daily,
        "recent": recent,
    }


def first_token_summary(
    *, room_id: int | None = None, window_days: int | None = None, limit: int = 500
) -> dict[str, Any]:
    return summarize_first_token_metrics(
        room_id=room_id,
        window_days=window_days,
        limit=limit,
        recent_limit=0,
    )["summary"]
