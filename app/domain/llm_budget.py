"""LLM token / 成本预算纯策略模型（P1-4）。

预算策略按 scope（global / room / agent / user）与窗口（turn / hour / day）
配置；超限时按严格程度选择 reject > degrade > warn，供 BudgetGuard 在执行
LLM 调用前统一裁决，并产生预算命中告警。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from app.domain.errors import GameError

BUDGET_SCOPES = ("global", "room", "agent", "user")
BUDGET_WINDOWS = ("turn", "hour", "day")
BUDGET_ENFORCEMENTS = ("warn", "degrade", "reject")
_ENFORCEMENT_RANK = {"allow": 0, "warn": 1, "degrade": 2, "reject": 3}


class LlmBudgetExceeded(GameError):
    """预算硬拒绝：在发起模型调用前阻断，不产生 llm_usage_record。"""

    def __init__(self, message: str, *, hits: list[dict[str, Any]] | None = None) -> None:
        super().__init__("LLM_BUDGET_EXCEEDED", message, 429)
        self.hits = list(hits or [])


@dataclass(frozen=True)
class BudgetPolicyView:
    id: int
    scope_type: str
    scope_id: str
    window: str
    max_tokens: int = 0
    max_cost_usd: float = 0.0
    enforcement: str = "warn"
    degrade_max_tokens: int = 256
    enabled: bool = True
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BudgetDecision:
    action: str = "allow"
    allowed: bool = True
    effective_max_tokens: int = 0
    hits: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "allowed": self.allowed,
            "effective_max_tokens": self.effective_max_tokens,
            "hits": list(self.hits),
            "alerts": list(self.alerts),
        }


def evaluate_budget(
    policies: Iterable[BudgetPolicyView],
    spent_by_policy: dict[int, tuple[int, float]],
    *,
    requested_max_tokens: int,
) -> BudgetDecision:
    """按已计算的各策略窗口消耗裁决一次调用。"""
    hits: list[dict[str, Any]] = []
    action = "allow"
    effective = int(requested_max_tokens or 0)
    for policy in policies:
        if not policy.enabled:
            continue
        spent_tokens, spent_cost = spent_by_policy.get(int(policy.id), (0, 0.0))
        exceeded = False
        if int(policy.max_tokens or 0) > 0 and spent_tokens >= int(policy.max_tokens):
            exceeded = True
        if float(policy.max_cost_usd or 0.0) > 0 and spent_cost >= float(
            policy.max_cost_usd
        ):
            exceeded = True
        if not exceeded:
            continue
        enforcement = (
            policy.enforcement if policy.enforcement in BUDGET_ENFORCEMENTS else "warn"
        )
        hit = {
            "policy_id": int(policy.id),
            "scope_type": policy.scope_type,
            "scope_id": policy.scope_id,
            "window": policy.window,
            "spent_tokens": int(spent_tokens),
            "spent_cost_usd": round(float(spent_cost), 6),
            "max_tokens": int(policy.max_tokens or 0),
            "max_cost_usd": round(float(policy.max_cost_usd or 0.0), 6),
            "enforcement": enforcement,
        }
        hits.append(hit)
        if _ENFORCEMENT_RANK[enforcement] > _ENFORCEMENT_RANK[action]:
            action = enforcement
        if enforcement == "degrade":
            cap = max(1, int(policy.degrade_max_tokens or 256))
            effective = min(effective, cap) if effective > 0 else cap
    if action == "reject":
        effective = 0
    return BudgetDecision(
        action=action,
        allowed=action != "reject",
        effective_max_tokens=int(effective),
        hits=hits,
    )


__all__ = [
    "BUDGET_SCOPES",
    "BUDGET_WINDOWS",
    "BUDGET_ENFORCEMENTS",
    "BudgetPolicyView",
    "BudgetDecision",
    "LlmBudgetExceeded",
    "evaluate_budget",
]
