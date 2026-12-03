"""检定状态机：大失败 / 失败 / 成功 / 大成功。

规则引擎只返回 degree + success；这里把它们归一成 AI 可直接消费的四态。
"""

from __future__ import annotations

CHECK_STATES = (
    "critical_failure",
    "failure",
    "success",
    "critical_success",
)

# 聚合多次检定时，越靠前越“坏”，用于决定本回合的叙事基调。
_STATE_PRIORITY = {
    "critical_failure": 0,
    "failure": 1,
    "critical_success": 2,
    "success": 3,
}


def state_from_result(degree: str, success: bool) -> str:
    """把引擎的 degree/success 归一成四态。"""
    if not success:
        if degree in {"fumble", "critical_failure"}:
            return "critical_failure"
        return "failure"
    if degree in {"critical", "critical_success"}:
        return "critical_success"
    return "success"


def aggregate_states(states: list[str]) -> str | None:
    """一次行动可能包含多个检定；取最坏的状态作为叙事基调。"""
    known = [state for state in states if state in _STATE_PRIORITY]
    if not known:
        return None
    return min(known, key=lambda state: _STATE_PRIORITY[state])


STATE_LABELS = {
    "critical_failure": "大失败",
    "failure": "失败",
    "success": "成功",
    "critical_success": "大成功",
}
