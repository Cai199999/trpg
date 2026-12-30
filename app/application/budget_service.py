"""LLM token / 成本预算策略、执行前硬控制与告警（P1-4）。

- 策略表 llm_budget_policy 按 scope（global/room/agent/user）+ window（turn/hour/day）
  配置 token/成本上限与 enforcement（warn/degrade/reject）；
- 消耗从统一用量账本 llm_usage_record 窗口内聚合得到；
- 每次 LLM 调用前 `enforce_llm_budget` 统一裁决：reject 抛
  `LlmBudgetExceeded`（不发起请求），degrade 收紧 max_tokens，warn 放行；
  命中时写 `llm.budget_alert` 事件（DM/内部观测，按策略+窗口+turn 去重节流）。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.config import settings
from app.domain.errors import GameError
from app.domain.llm_budget import (
    BUDGET_ENFORCEMENTS,
    BUDGET_SCOPES,
    BUDGET_WINDOWS,
    BudgetDecision,
    BudgetPolicyView,
    LlmBudgetExceeded,
    evaluate_budget,
)
from app.domain.trace import current_trace_context, current_trace_id
from app.infrastructure.db.models import (
    Event,
    LlmBudgetAlert,
    LlmBudgetPolicy,
    LlmUsageRecord,
    Room,
    utcnow,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

_ALERT_CACHE: dict[str, float] = {}
_ALERT_CACHE_LOCK = threading.Lock()
ALERT_DEDUPE_SECONDS = 120.0


def clear_budget_alert_cache() -> None:
    with _ALERT_CACHE_LOCK:
        _ALERT_CACHE.clear()


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _policy_dict(row: LlmBudgetPolicy) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "scope_type": row.scope_type,
        "scope_id": row.scope_id,
        "window": row.window,
        "max_tokens": int(row.max_tokens or 0),
        "max_cost_usd": round(float(row.max_cost_usd or 0.0), 6),
        "enforcement": row.enforcement,
        "degrade_max_tokens": int(row.degrade_max_tokens or 256),
        "enabled": bool(row.enabled),
        "note": row.note,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def _policy_view(row: LlmBudgetPolicy) -> BudgetPolicyView:
    return BudgetPolicyView(
        id=int(row.id),
        scope_type=str(row.scope_type),
        scope_id=str(row.scope_id or ""),
        window=str(row.window),
        max_tokens=int(row.max_tokens or 0),
        max_cost_usd=float(row.max_cost_usd or 0.0),
        enforcement=str(row.enforcement or "warn"),
        degrade_max_tokens=int(row.degrade_max_tokens or 256),
        enabled=bool(row.enabled),
        note=str(row.note or ""),
    )


class BudgetService:
    """预算策略 CRUD 与窗口消耗查询。"""

    def list_policies(
        self, *, enabled_only: bool = False, scope_type: str = ""
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            query = select(LlmBudgetPolicy).order_by(LlmBudgetPolicy.id)
            if enabled_only:
                query = query.where(LlmBudgetPolicy.enabled.is_(True))
            if scope_type:
                query = query.where(LlmBudgetPolicy.scope_type == scope_type)
            return [_policy_dict(row) for row in session.scalars(query).all()]

    def upsert_policy(
        self,
        *,
        scope_type: str,
        scope_id: str = "",
        window: str = "hour",
        max_tokens: int = 0,
        max_cost_usd: float = 0.0,
        enforcement: str = "warn",
        degrade_max_tokens: int = 256,
        enabled: bool = True,
        note: str = "",
    ) -> dict[str, Any]:
        scope_type = str(scope_type or "").strip().lower()
        window = str(window or "").strip().lower()
        enforcement = str(enforcement or "").strip().lower()
        if scope_type not in BUDGET_SCOPES:
            raise GameError(
                "BUDGET_POLICY_INVALID", f"非法预算 scope：{scope_type}", 422
            )
        if window not in BUDGET_WINDOWS:
            raise GameError(
                "BUDGET_POLICY_INVALID", f"非法预算窗口：{window}", 422
            )
        if enforcement not in BUDGET_ENFORCEMENTS:
            raise GameError(
                "BUDGET_POLICY_INVALID", f"非法超限动作：{enforcement}", 422
            )
        scope_id = str(scope_id or "").strip()
        if scope_type != "global" and not scope_id:
            raise GameError(
                "BUDGET_POLICY_INVALID",
                "非 global 预算必须提供 scope_id（room/user id 或 agent 名称）",
                422,
            )
        if scope_type == "global":
            scope_id = ""
        max_tokens = max(0, int(max_tokens or 0))
        max_cost_usd = max(0.0, float(max_cost_usd or 0.0))
        if max_tokens <= 0 and max_cost_usd <= 0:
            raise GameError(
                "BUDGET_POLICY_INVALID", "max_tokens 与 max_cost_usd 至少一个大于 0", 422
            )
        degrade_max_tokens = max(1, int(degrade_max_tokens or 256))
        now = utcnow().replace(microsecond=0)
        with db_session() as session:
            row = session.scalar(
                select(LlmBudgetPolicy).where(
                    LlmBudgetPolicy.scope_type == scope_type,
                    LlmBudgetPolicy.scope_id == scope_id,
                    LlmBudgetPolicy.window == window,
                )
            )
            if row is None:
                row = LlmBudgetPolicy(
                    scope_type=scope_type,
                    scope_id=scope_id,
                    window=window,
                    created_at=now,
                )
                session.add(row)
            row.max_tokens = max_tokens
            row.max_cost_usd = max_cost_usd
            row.enforcement = enforcement
            row.degrade_max_tokens = degrade_max_tokens
            row.enabled = bool(enabled)
            row.note = str(note or "")[:300]
            row.updated_at = now
            if row.created_at is None:
                row.created_at = now
            session.flush()
            return _policy_dict(row)

    def delete_policy(self, policy_id: int) -> bool:
        with db_session() as session:
            row = session.get(LlmBudgetPolicy, int(policy_id))
            if row is None:
                return False
            session.delete(row)
            return True

    def window_start(self, window: str, now: datetime | None = None) -> datetime:
        current = _as_utc(now or utcnow()) or utcnow()
        if window == "hour":
            return current - timedelta(hours=1)
        if window == "day":
            return current - timedelta(days=1)
        return current - timedelta(days=7)

    def spent_for_policy(
        self,
        policy: BudgetPolicyView,
        *,
        now: datetime | None = None,
        room_id: int | None = None,
        profile_id: int | None = None,
        agent: str = "",
        turn_id: str = "",
    ) -> tuple[int, float]:
        """返回策略作用域在时间窗内的累计 (tokens, cost_usd)。"""
        context = current_trace_context()
        if room_id is None and context is not None:
            room_id = context.room_id
        if profile_id is None and context is not None:
            profile_id = context.profile_id
        if not turn_id and context is not None:
            turn_id = context.turn_id
        current = _as_utc(now or utcnow()) or utcnow()
        cutoff = self.window_start(policy.window, current)
        with db_session() as session:
            query = select(LlmUsageRecord).where(
                LlmUsageRecord.created_at >= cutoff
            ).order_by(LlmUsageRecord.id.desc())
            if policy.scope_type == "room" and room_id is not None:
                query = query.where(LlmUsageRecord.room_id == int(room_id))
            if policy.scope_type == "user" and profile_id is not None:
                query = query.where(LlmUsageRecord.profile_id == int(profile_id))
            rows = list(session.scalars(query.limit(5000)).all())
        spent_tokens = 0
        spent_cost = 0.0
        for row in rows:
            meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            if policy.window == "turn":
                if not turn_id or str(meta.get("turn_id") or "") != str(turn_id):
                    continue
            if policy.scope_type == "room":
                if room_id is None or int(row.room_id or 0) != int(room_id):
                    continue
            elif policy.scope_type == "user":
                if profile_id is None or int(row.profile_id or 0) != int(profile_id):
                    continue
            elif policy.scope_type == "agent":
                if str(meta.get("agent") or "") != policy.scope_id:
                    continue
            elif policy.scope_type == "global":
                pass
            else:
                continue
            spent_tokens += int(row.total_tokens or 0)
            spent_cost += float(row.cost_usd or 0.0)
        return spent_tokens, round(spent_cost, 6)


def _should_emit_alert(key: str, now: float | None = None) -> bool:
    current = time.monotonic() if now is None else now
    with _ALERT_CACHE_LOCK:
        expired = [
            item_key
            for item_key, at in _ALERT_CACHE.items()
            if current - at > ALERT_DEDUPE_SECONDS
        ]
        for item_key in expired:
            _ALERT_CACHE.pop(item_key, None)
        if key in _ALERT_CACHE:
            return False
        _ALERT_CACHE[key] = current
        return True


def _record_budget_alert(
    *,
    room_id: int | None,
    decision: BudgetDecision,
    agent: str,
    phase: str,
    model: str,
    requested_max_tokens: int,
    room_scope_id: str = "",
) -> None:
    if not decision.hits:
        return
    trace = current_trace_context()
    trace_id = trace.trace_id if trace is not None else ""
    turn_id = trace.turn_id if trace is not None else ""
    resolved_room_id = room_id if room_id is not None else (
        trace.room_id if trace is not None else None
    )
    if not resolved_room_id:
        return
    payload = {
        "trace_id": trace_id,
        "turn_id": turn_id,
        "action": decision.action,
        "agent": str(agent or ""),
        "phase": str(phase or ""),
        "model": str(model or ""),
        "requested_max_tokens": int(requested_max_tokens or 0),
        "effective_max_tokens": int(decision.effective_max_tokens or 0),
        "hits": decision.hits,
        "room_scope_id": str(room_scope_id or ""),
    }
    for hit in decision.hits:
        key = (
            f"policy:{hit.get('policy_id')}:{hit.get('window')}:"
            f"{turn_id or trace_id or 'global'}"
        )
        if not _should_emit_alert(key):
            continue
        try:
            with db_session() as session:
                session.add(
                    LlmBudgetAlert(
                        policy_id=int(hit.get("policy_id") or 0) or None,
                        room_id=int(resolved_room_id)
                        if resolved_room_id
                        else None,
                        trace_id=trace_id[:80],
                        turn_id=turn_id[:64],
                        action=str(decision.action or "warn")[:16],
                        enforcement=str(hit.get("enforcement") or "warn")[:16],
                        scope_type=str(hit.get("scope_type") or "")[:16],
                        scope_id=str(hit.get("scope_id") or "")[:80],
                        window=str(hit.get("window") or "")[:16],
                        spent_tokens=int(hit.get("spent_tokens") or 0),
                        spent_cost_usd=float(hit.get("spent_cost_usd") or 0.0),
                        max_tokens=int(hit.get("max_tokens") or 0),
                        max_cost_usd=float(hit.get("max_cost_usd") or 0.0),
                        agent=str(agent or "")[:64],
                        phase=str(phase or "")[:32],
                        model=str(model or "")[:120],
                        requested_max_tokens=int(requested_max_tokens or 0),
                        effective_max_tokens=int(
                            decision.effective_max_tokens or 0
                        ),
                        payload_json={**payload, "hit": hit},
                        created_at=utcnow().replace(microsecond=0),
                    )
                )
                room = session.get(Room, int(resolved_room_id))
                if room is not None:
                    GameRepository().append_event(
                        session,
                        room,
                        "llm.budget_alert",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {**payload, "hit": hit},
                        canon=False,
                    )
        except Exception:  # noqa: BLE001 - 观测告警失败不能阻断主业务
            return


def evaluate_llm_budget(
    *,
    agent: str,
    phase: str,
    model: str,
    requested_max_tokens: int,
    room_id: int | None = None,
    profile_id: int | None = None,
    purpose: str = "",
) -> BudgetDecision:
    """统一预算裁决：读取启用策略→计算窗口消耗→按 warn/degrade/reject 决策并告警。"""
    del purpose
    trace = current_trace_context()
    if room_id is None and trace is not None:
        room_id = trace.room_id
    if profile_id is None and trace is not None:
        profile_id = trace.profile_id
    turn_id = trace.turn_id if trace is not None else ""
    service = BudgetService()
    policies = [
        BudgetPolicyView(**_without_created_fields(item))
        for item in service.list_policies(enabled_only=True)
    ]
    matching: list[BudgetPolicyView] = []
    for policy in policies:
        if policy.scope_type == "global":
            matching.append(policy)
        elif policy.scope_type == "room":
            if room_id is not None and str(policy.scope_id) == str(int(room_id)):
                matching.append(policy)
        elif policy.scope_type == "agent":
            if str(policy.scope_id) == str(agent or ""):
                matching.append(policy)
        elif policy.scope_type == "user":
            if profile_id is not None and str(policy.scope_id) == str(int(profile_id)):
                matching.append(policy)
    if not matching:
        return BudgetDecision(
            action="allow",
            allowed=True,
            effective_max_tokens=int(requested_max_tokens or 0),
        )
    spent: dict[int, tuple[int, float]] = {}
    for policy in matching:
        spent[policy.id] = service.spent_for_policy(
            policy,
            room_id=room_id,
            profile_id=profile_id,
            agent=agent,
            turn_id=turn_id,
        )
    decision = evaluate_budget(
        matching, spent, requested_max_tokens=int(requested_max_tokens or 0)
    )
    if decision.hits:
        _record_budget_alert(
            room_id=room_id,
            decision=decision,
            agent=agent,
            phase=phase,
            model=model,
            requested_max_tokens=int(requested_max_tokens or 0),
            room_scope_id=str(room_id) if room_id is not None else "",
        )
    return decision


def _without_created_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(item["id"]),
        "scope_type": item["scope_type"],
        "scope_id": item["scope_id"],
        "window": item["window"],
        "max_tokens": int(item["max_tokens"]),
        "max_cost_usd": float(item["max_cost_usd"]),
        "enforcement": item["enforcement"],
        "degrade_max_tokens": int(item["degrade_max_tokens"]),
        "enabled": bool(item["enabled"]),
        "note": item.get("note") or "",
    }


def enforce_llm_budget(
    *,
    agent: str,
    phase: str,
    model: str,
    requested_max_tokens: int,
    room_id: int | None = None,
    profile_id: int | None = None,
) -> BudgetDecision:
    """执行前预算门禁：reject 抛 LlmBudgetExceeded；返回最终预算决策。"""
    decision = evaluate_llm_budget(
        agent=agent,
        phase=phase,
        model=model,
        requested_max_tokens=requested_max_tokens,
        room_id=room_id,
        profile_id=profile_id,
    )
    if not decision.allowed:
        hit = decision.hits[0] if decision.hits else {}
        raise LlmBudgetExceeded(
            "LLM 预算已超限（"
            f"{hit.get('scope_type')}:{hit.get('scope_id')} / {hit.get('window')} "
            f"tokens={hit.get('spent_tokens')}/{hit.get('max_tokens')} "
            f"cost={hit.get('spent_cost_usd')}/{hit.get('max_cost_usd')}）",
            hits=decision.hits,
        )
    return decision


def budget_cost_trends(*, days: int = 7, room_id: int | None = None) -> dict[str, Any]:
    """质量中台成本/预算趋势：按日 token/cost 与预算告警/命中聚合。"""
    from collections import defaultdict

    flush_from = utcnow() - timedelta(days=max(1, int(days or 7)))
    with db_session() as session:
        usage_query = select(LlmUsageRecord).where(
            LlmUsageRecord.created_at >= flush_from
        ).order_by(LlmUsageRecord.id.desc())
        if room_id is not None:
            usage_query = usage_query.where(LlmUsageRecord.room_id == int(room_id))
        usage_rows = list(session.scalars(usage_query.limit(10000)).all())
        alert_query = select(LlmBudgetAlert).where(
            LlmBudgetAlert.created_at >= flush_from
        ).order_by(LlmBudgetAlert.id.desc())
        if room_id is not None:
            alert_query = alert_query.where(
                LlmBudgetAlert.room_id == int(room_id)
            )
        alert_rows = list(session.scalars(alert_query.limit(5000)).all())

    daily: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "date": "",
            "records": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "budget_alerts": 0,
            "budget_warn": 0,
            "budget_degrade": 0,
            "budget_reject": 0,
        }
    )
    by_agent: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    for row in usage_rows:
        created = _as_utc(row.created_at) or utcnow()
        day = created.date().isoformat()
        bucket = daily[day]
        bucket["date"] = day
        bucket["records"] += 1
        bucket["prompt_tokens"] += int(row.prompt_tokens or 0)
        bucket["completion_tokens"] += int(row.completion_tokens or 0)
        bucket["total_tokens"] += int(row.total_tokens or 0)
        bucket["cost_usd"] = round(
            float(bucket["cost_usd"]) + float(row.cost_usd or 0.0), 6
        )
        meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
        agent_key = str(meta.get("agent") or row.purpose or "unknown")
        agent_bucket = by_agent.setdefault(
            agent_key,
            {"records": 0, "total_tokens": 0, "cost_usd": 0.0},
        )
        agent_bucket["records"] += 1
        agent_bucket["total_tokens"] += int(row.total_tokens or 0)
        agent_bucket["cost_usd"] = round(
            float(agent_bucket["cost_usd"]) + float(row.cost_usd or 0.0), 6
        )
        model_key = str(row.model or "unknown")
        model_bucket = by_model.setdefault(
            model_key,
            {"records": 0, "total_tokens": 0, "cost_usd": 0.0},
        )
        model_bucket["records"] += 1
        model_bucket["total_tokens"] += int(row.total_tokens or 0)
        model_bucket["cost_usd"] = round(
            float(model_bucket["cost_usd"]) + float(row.cost_usd or 0.0), 6
        )
    alerts: list[dict[str, Any]] = []
    for alert in alert_rows:
        payload = alert.payload_json if isinstance(alert.payload_json, dict) else {}
        created = _as_utc(alert.created_at) or utcnow()
        day = created.date().isoformat()
        bucket = daily[day]
        bucket["date"] = day
        bucket["budget_alerts"] += 1
        action = str(alert.action or payload.get("action") or "warn")
        if action in {"warn", "degrade", "reject"}:
            bucket[f"budget_{action}"] += 1
        if len(alerts) < 100:
            alerts.append(
                {
                    "alert_id": int(alert.id),
                    "policy_id": alert.policy_id,
                    "room_id": alert.room_id,
                    "trace_id": str(alert.trace_id or ""),
                    "turn_id": str(alert.turn_id or ""),
                    "action": action,
                    "enforcement": str(alert.enforcement or ""),
                    "agent": str(alert.agent or ""),
                    "phase": str(alert.phase or ""),
                    "model": str(alert.model or ""),
                    "spent_tokens": int(alert.spent_tokens or 0),
                    "spent_cost_usd": round(
                        float(alert.spent_cost_usd or 0.0), 6
                    ),
                    "max_tokens": int(alert.max_tokens or 0),
                    "max_cost_usd": round(
                        float(alert.max_cost_usd or 0.0), 6
                    ),
                    "hits": list(payload.get("hits") or []),
                    "created_at": created.isoformat(),
                }
            )
    series = [daily[day] for day in sorted(daily)]
    return {
        "schema_version": "cost_budget.v1",
        "days": max(1, int(days or 7)),
        "room_id": room_id,
        "daily": series,
        "by_agent": dict(sorted(by_agent.items())),
        "by_model": dict(sorted(by_model.items())),
        "budget_alerts": alerts,
        "alerts_count": len(alert_rows),
        "policies": BudgetService().list_policies(),
    }
