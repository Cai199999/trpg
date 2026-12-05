"""CoC 守秘人契约：把真实跑团的“失败前进、NPC 立场、线索纪律”
固化成 Agent 行为约束与确定性结算。

作用范围仅限 CoC 7e：
- ``keeper_contract``：返回注入系统提示的守秘人原则；
- ``apply_failure_forward``：节点没有配置 ``failure_effects`` 时，
  给失败检定一个确定性的时间代价，避免“失败零成本前进”；
- 返回值会进入叙事上下文与回合快照，供诊断统计。

边界：
- 只追加时间与压力计数，不凭空生成线索、不改变节点路由；
- 已配置 ``failure_effects`` 的节点仍走原有资源代价，不重复扣费；
- 其他规则集调用时返回 ``None``，不改变行为。
"""

from __future__ import annotations

from typing import Any

KEEPER_CONTRACT_ID = "coc_keeper_v1"
COC_RULESET_IDS = {"coc7e"}

KEEPER_PRINCIPLES: tuple[str, ...] = (
    "失败前进：检定失败不阻断剧情，但必须付出可见代价（时间、资源、"
    "NPC 态度或危险逼近）；系统给出 keeper_consequence 时必须写进叙事。",
    "NPC 不是问答机：每个 NPC 有 goal / attitude / secret；先表现立场与回避，"
    "再按玩家建立的信任或施压程度分层给出 knowledge，不一次倾倒全部信息。",
    "线索三源：环境细节、物品与访谈都可以提供线索；不要只靠检定成功发线索，"
    "也不得发明 run sheet 之外的关键事实。",
    "理智压力：用感官错位、身体反应与代价写恐惧；不直接报 SAN/HP 数字或规则术语。",
    "场景收束：用新发现、危险逼近或 NPC 反应收尾，不要列“下一步可以……”的选项。",
    "调查自主：给出可观察的线索与可接近的地点，不替玩家选择路线。",
)


def keeper_contract(ruleset_id: str | None) -> dict[str, Any] | None:
    """返回 CoC 守秘人契约；其他规则集返回 None。"""
    if ruleset_id not in COC_RULESET_IDS:
        return None
    return {
        "id": KEEPER_CONTRACT_ID,
        "label": "CoC 守秘人契约",
        "principles": list(KEEPER_PRINCIPLES),
    }


def apply_failure_forward(
    state: dict[str, Any],
    *,
    ruleset_id: str | None,
    node_id: str,
    outcome: str,
    clock_min: int,
) -> dict[str, Any] | None:
    """失败前进：没有配置资源代价的 CoC 节点，以时间与压力作为代价。

    ``clock_min`` 小于等于 0 或非 CoC 规则时返回 None。
    """
    if ruleset_id not in COC_RULESET_IDS or clock_min <= 0:
        return None
    before = int(state.get("clock_min", 0) or 0)
    delta = int(clock_min)
    state["clock_min"] = before + delta
    pressure = int(state.get("failure_pressure", 0) or 0) + 1
    state["failure_pressure"] = pressure
    return {
        "mode": "coc",
        "kind": "time",
        "node_id": node_id,
        "outcome": outcome,
        "clock_min": delta,
        "clock_before": before,
        "clock_after": int(state["clock_min"]),
        "pressure": pressure,
        "narrative_hint": (
            f"失败的代价是时间：你们多花了 {delta} 分钟，" "周围的环境因此更近了一步。"
        ),
    }
