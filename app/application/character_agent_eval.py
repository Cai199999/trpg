"""角色 Agent 稳定性回归：比较当前采样与基线。

边界：
- 只比较指标，不调用模型；
- 失败数必须不增加；
- 成功率下降超过阈值即回归；
- 延迟/成本允许小幅波动，避免网络抖动误报。
"""

from __future__ import annotations

from typing import Any


def compare_stability(
    current: dict[str, Any],
    baseline: dict[str, Any],
    *,
    max_rate_drop: float = 0.05,
    max_latency_increase: float = 0.25,
    max_cost_increase: float = 0.25,
) -> dict[str, Any]:
    base = baseline.get("summary") or baseline
    reasons: list[str] = []

    for key in (
        "model_rate",
        "signature_2_3_rate",
        "name_valid_rate",
        "occupation_match_rate",
    ):
        if float(current.get(key) or 0) < float(base.get(key) or 0) - max_rate_drop:
            reasons.append(f"{key} 下降超过阈值")

    base_latency = float(base.get("avg_latency_ms") or 0)
    if base_latency and float(current.get("avg_latency_ms") or 0) > base_latency * (
        1 + max_latency_increase
    ):
        reasons.append("avg_latency_ms 上升超过阈值")

    base_cost = float(base.get("estimated_cost_usd") or 0)
    if base_cost and float(current.get("estimated_cost_usd") or 0) > base_cost * (
        1 + max_cost_increase
    ):
        reasons.append("estimated_cost_usd 上升超过阈值")

    if int(current.get("failures") or 0) > int(base.get("failures") or 0):
        reasons.append("失败数增加")

    return {
        "regression": bool(reasons),
        "reasons": reasons,
        "deltas": {
            key: round(float(current.get(key) or 0) - float(base.get(key) or 0), 6)
            for key in (
                "model_rate",
                "signature_2_3_rate",
                "name_valid_rate",
                "occupation_match_rate",
                "avg_latency_ms",
                "estimated_cost_usd",
                "failures",
            )
        },
    }
