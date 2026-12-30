"""运行期语义一致性审核平台记录与趋势。

- 只保存状态/问题码/模型/延迟，不保存叙事原文或玩家输入；
- 仅记录实际调用结果（status=ok/error），disabled/sampled_out 不落库避免噪声；
- 写入失败使用 savepoint 兜底，不阻断对局事务；
- 供质量中台趋势、summary 与自动调优建议读取。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.infrastructure.db.models import SemanticReviewRecord, utcnow
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "semantic_review_platform.v1"
_RECORDED_STATUSES = {"ok", "error"}


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def record_semantic_review(
    session: Any,
    *,
    room_id: int | None,
    turn_id: str,
    semantic: dict[str, Any] | None,
    blocked: bool = False,
    revision_applied: bool = False,
) -> dict[str, Any] | None:
    """把一次实际语义审核结果写入运行期记录表（同一事务 savepoint 兜底）。"""
    payload = semantic if isinstance(semantic, dict) else {}
    status = str(payload.get("status") or "")
    if status not in _RECORDED_STATUSES:
        return None
    issues = [
        item for item in (payload.get("issues") or []) if isinstance(item, dict)
    ]
    codes: list[str] = []
    for item in issues:
        code = str(item.get("code") or "semantic.contradiction")
        if code not in codes:
            codes.append(code)
    row = SemanticReviewRecord(
        room_id=int(room_id) if room_id is not None else None,
        turn_id=str(turn_id or "")[:32],
        status=status[:16],
        ok=bool(payload.get("ok", True)),
        blocked=bool(blocked),
        issue_count=len(issues),
        issue_codes_json=codes,
        model=str(payload.get("model") or "")[:120],
        latency_ms=int(round(float(payload.get("latency_ms") or 0))),
        revision_applied=bool(revision_applied),
        error=str(payload.get("error") or "")[:300],
        created_at=utcnow(),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except Exception:  # noqa: BLE001 - 观测记录失败不阻断对局事务
        return None
    return _record_dict(row)


def _record_dict(row: SemanticReviewRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "room_id": row.room_id,
        "turn_id": row.turn_id,
        "status": row.status,
        "ok": bool(row.ok),
        "blocked": bool(row.blocked),
        "issue_count": int(row.issue_count or 0),
        "issue_codes": list(row.issue_codes_json or []),
        "model": row.model,
        "latency_ms": int(row.latency_ms or 0),
        "revision_applied": bool(row.revision_applied),
        "error": row.error,
        "created_at": _iso(row.created_at),
    }


def list_records(
    *,
    room_id: int | None = None,
    status: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    with db_session() as session:
        query = select(SemanticReviewRecord).order_by(SemanticReviewRecord.id.desc())
        if room_id is not None:
            query = query.where(SemanticReviewRecord.room_id == int(room_id))
        if status:
            query = query.where(SemanticReviewRecord.status == str(status)[:16])
        rows = list(
            session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
        )
    return [_record_dict(row) for row in rows]


def _summary_from_rows(
    rows: list[SemanticReviewRecord], *, window_days: int | None
) -> dict[str, Any]:
    if window_days is not None and int(window_days) > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
        filtered: list[SemanticReviewRecord] = []
        for row in rows:
            created = row.created_at
            if created is None:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= cutoff:
                filtered.append(row)
        rows = filtered
    total = len(rows)
    ok_calls = 0
    passed = 0
    failed = 0
    errors = 0
    blocked = 0
    revisions_applied = 0
    issue_codes: dict[str, int] = {}
    by_model: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_day: dict[str, dict[str, Any]] = {}
    latencies: list[float] = []
    for row in rows:
        status = str(row.status or "ok")
        by_status[status] = by_status.get(status, 0) + 1
        if row.model:
            by_model[row.model] = by_model.get(row.model, 0) + 1
        if int(row.latency_ms or 0) > 0:
            latencies.append(float(row.latency_ms))
        if bool(row.blocked):
            blocked += 1
        if bool(row.revision_applied):
            revisions_applied += 1
        day = "unknown"
        if row.created_at is not None:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            day = created.astimezone(timezone.utc).date().isoformat()
        bucket = by_day.setdefault(
            day,
            {"date": day, "total": 0, "passed": 0, "failed": 0, "errors": 0},
        )
        bucket["total"] += 1
        if status == "error":
            errors += 1
            bucket["errors"] += 1
            continue
        ok_calls += 1
        if bool(row.ok):
            passed += 1
            bucket["passed"] += 1
        else:
            failed += 1
            bucket["failed"] += 1
            for code in row.issue_codes_json or []:
                issue_codes[str(code)] = issue_codes.get(str(code), 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "window_days": int(window_days) if window_days else None,
        "total": total,
        "ok_calls": ok_calls,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "pass_rate": round(passed / ok_calls, 3) if ok_calls else 0.0,
        "fail_rate": round(failed / ok_calls, 3) if ok_calls else 0.0,
        "error_rate": round(errors / total, 3) if total else 0.0,
        "blocked": blocked,
        "revisions_applied": revisions_applied,
        "issue_codes": dict(
            sorted(issue_codes.items(), key=lambda item: (-item[1], item[0]))
        ),
        "by_status": by_status,
        "by_model": by_model,
        "by_day": [by_day[day] for day in sorted(by_day)],
        "average_latency_ms": (
            round(sum(latencies) / len(latencies), 1) if latencies else None
        ),
        "latest": _record_dict(rows[0]) if rows else None,
    }


def summary(*, window_days: int | None = 30) -> dict[str, Any]:
    with db_session() as session:
        rows = list(
            session.scalars(
                select(SemanticReviewRecord).order_by(SemanticReviewRecord.id.desc())
            ).all()
        )
    return _summary_from_rows(rows, window_days=window_days)
