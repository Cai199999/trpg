"""CoC 守秘人契约：把真实跑团的“失败前进、NPC 立场、线索纪律”
固化成 Agent 行为约束与确定性结算。

作用范围仅限 CoC 7e：
- ``keeper_contract``：返回注入系统提示的守秘人原则；
- ``failure_forward_clock_minutes``：按失败等级（普通失败/大失败）、
  场景压力档位（low/normal/high）与节点覆写计算失败前进时间；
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
    "NPC 不是问答机：每个 NPC 有 goal / attitude / secret，以及可选 reluctance；"
    "先表现立场、回避与不愿提及的话题。深入交涉必须调用 npc_talk，"
    "由系统按 trust 返回 NPC 愿意透露的 knowledge；reluctance 中的旧事/痛处"
    "不得主动展开，表现回避时不要直接说“别问了/别再提了”，而是用沉默、短暂停顿、"
    "转移话题或借故做事带过；除非信任足够且被直接请求，也只能简短、克制地透露；"
    "未返回的信息不得自行补全、不得暗示或说出 NPC 秘密。",
    "线索三源：环境细节、物品与访谈都可以提供线索；不要只靠检定成功发线索，"
    "也不得发明 run sheet 之外的关键事实。",
    "理智压力：用感官错位、身体反应与代价写恐惧；不直接报 SAN/HP 数字或规则术语。",
    "场景收束：用新发现、危险逼近或 NPC 反应收尾，不要列“下一步可以……”的选项。",
    "调查自主：给出可观察的线索与可接近的地点，不替玩家选择路线。",
    "世界优先：你扮演叙述者、世界与所有 NPC，不服务于单一角色的愿望；"
    "世界有自己的逻辑，玩家的选择在其中产生后果。",
    "不替玩家决策：不写主角的决定、核心台词与内心结论；只呈现环境、"
    "NPC 反应与后果，选择权始终留给玩家。",
    "失败改变世界：不要只写“你失败了”；让失败产生可见后果——惊动了什么、"
    "错过了什么、暴露了什么。",
    "开放式收尾：用新发现、危险逼近或 NPC 反应收束，不列“下一步可以……”的菜单。",
    "信息优先：每段只保留推动行动的线索、危险、NPC 反应与可观察细节；"
    "氛围描写最多一个感官细节，不要连续比喻或大段环境铺陈。",
    "世界变化要落库：叙事中出现的持久世界变化（门被打开、灯被移动、"
    "NPC 改变位置、物品被拿走、时间推进）必须在同一回合调用对应工具写入状态；"
    "不能只写在叙事里而不落库。",
    "物品与数值以实时状态为准：角色是否持有某物、在谁手里、属性与资源多少，"
    "由背包/道具记录、角色卡与场景状态决定，叙事不得按玩家预设凭空变更；"
    "需要检定、判定或使用物品时，从实际的角色属性/技能与持有物品中选择，"
    "不得虚构角色卡没有的属性、技能或道具；需要转移、使用或消耗时通过对应工具结算。",
    "角色知识边界：角色和 NPC 只能依据已发现的线索、自己的背景与暗线行动；"
    "run sheet 中的 gm_truth 和未公开秘密是 KP 的真相，不是角色已知。"
    "在玩家通过线索或结论确认前，不得让任何角色断言未揭示的真相，"
    "也不得让角色把某人说成异象源头、被附身者或仪式核心。",
)

TRUST_LABELS: dict[int, str] = {
    0: "戒备",
    1: "松动",
    2: "愿意多说",
    3: "基本信任",
}


def trust_label(value: int) -> str:
    """把 0–3 的 NPC 信任值转成可读标签。"""
    trust = max(0, min(len(TRUST_LABELS) - 1, int(value)))
    return TRUST_LABELS.get(trust, TRUST_LABELS[0])


def behavior_for_trust(trust: int, policy: dict[str, Any]) -> dict[str, Any] | None:
    """按信任值从策略里选出当前行为；阈值越具体越优先。"""
    behaviors = policy.get("behaviors") if isinstance(policy, dict) else None
    if not isinstance(behaviors, list):
        return None
    eligible: list[dict[str, Any]] = []
    for item in behaviors:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        minimum = item.get("min_trust")
        maximum = item.get("max_trust")
        if minimum is not None and trust < int(minimum):
            continue
        if maximum is not None and trust > int(maximum):
            continue
        eligible.append(item)
    if not eligible:
        return None
    eligible.sort(
        key=lambda item: (
            int(item.get("min_trust") if item.get("min_trust") is not None else -99),
            -int(item.get("max_trust") if item.get("max_trust") is not None else 99),
        ),
        reverse=True,
    )
    return eligible[0]


def behavior_flag_names(npc_id: str, behavior: dict[str, Any] | None) -> set[str]:
    """行为 flag 同时保留通用名与 NPC 专属名，便于结局做精细判定。"""
    names: set[str] = set()
    for raw in (behavior or {}).get("flags") or []:
        flag = str(raw)
        names.add(flag)
        if flag.startswith("npc_"):
            names.add(f"{flag}:{npc_id}")
    return names


def all_behavior_flag_names(policy: dict[str, Any], npc_id: str) -> set[str]:
    names: set[str] = set()
    for behavior in (policy or {}).get("behaviors") or []:
        if isinstance(behavior, dict):
            names.update(behavior_flag_names(npc_id, behavior))
    return names


def knowledge_for_trust(npc: dict[str, Any], trust: int) -> list[str]:
    """按信任层返回 NPC 愿意透露的 knowledge。

    - 0 层只表现态度，不给事实；
    - 优先使用 ``knowledge_tiers``（每层一组），否则按 ``knowledge`` 原顺序
      逐层开放：trust=1 给第 1 条，trust=2 给前 2 条，trust=3 给全部；
    - 绝不返回 ``secret``。
    """
    trust = max(0, min(3, int(trust)))
    if trust <= 0:
        return []
    tiers = npc.get("knowledge_tiers")
    if isinstance(tiers, list) and tiers:
        allowed: list[str] = []
        for tier in tiers[:trust]:
            items = tier if isinstance(tier, list) else [tier]
            allowed.extend(str(item) for item in items if str(item).strip())
        return list(dict.fromkeys(allowed))
    knowledge = [
        str(item) for item in (npc.get("knowledge") or []) if str(item).strip()
    ]
    return knowledge[: min(trust, len(knowledge))]


def keeper_contract(ruleset_id: str | None) -> dict[str, Any] | None:
    """返回 CoC 守秘人契约；其他规则集返回 None。"""
    if ruleset_id not in COC_RULESET_IDS:
        return None
    return {
        "id": KEEPER_CONTRACT_ID,
        "label": "CoC 守秘人契约",
        "principles": list(KEEPER_PRINCIPLES),
    }


FAILURE_PRESSURE_LABELS: dict[str, str] = {
    "low": "低",
    "normal": "常规",
    "high": "高",
}


def failure_forward_clock_minutes(
    node: dict[str, Any] | None,
    *,
    outcome: str,
    pressure: str,
    base_clock_min: int,
    low_clock_min: int | None = None,
    high_clock_min: int | None = None,
    critical_multiplier: int = 2,
) -> int:
    """按失败等级与场景压力计算失败前进的时间代价（分钟）。

    优先级：
    1. 节点显式覆写：普通失败读 ``failure_clock_min``，大失败读
       ``critical_failure_clock_min``；
    2. 场景压力档位：low / normal / high 分别映射到配置的基础分钟；
    3. 大失败在普通失败基础上乘以 ``critical_multiplier``。

    规则数值来自配置与模组数据，函数内不写死具体剧情或节点 id。
    """
    node_data = node or {}
    if outcome == "critical_failure":
        override = node_data.get("critical_failure_clock_min")
    else:
        override = node_data.get("failure_clock_min")
    if override is not None:
        return max(0, int(override))
    level = str(pressure or "normal").strip().lower()
    if level == "low" and low_clock_min is not None:
        minutes = int(low_clock_min)
    elif level == "high" and high_clock_min is not None:
        minutes = int(high_clock_min)
    else:
        minutes = int(base_clock_min)
    if outcome == "critical_failure":
        minutes *= max(1, int(critical_multiplier))
    return max(0, minutes)


def apply_failure_forward(
    state: dict[str, Any],
    *,
    ruleset_id: str | None,
    node_id: str,
    outcome: str,
    clock_min: int,
    pressure: str = "normal",
) -> dict[str, Any] | None:
    """失败前进：没有配置资源代价的 CoC 节点，以时间与压力作为代价。

    ``clock_min`` 小于等于 0 或非 CoC 规则时返回 None。
    """
    if ruleset_id not in COC_RULESET_IDS or clock_min <= 0:
        return None
    before = int(state.get("clock_min", 0) or 0)
    delta = int(clock_min)
    state["clock_min"] = before + delta
    pressure_count = int(state.get("failure_pressure", 0) or 0) + 1
    state["failure_pressure"] = pressure_count
    pressure_level = str(pressure or "normal").strip().lower()
    level_label = "大失败" if outcome == "critical_failure" else "普通失败"
    pressure_label = FAILURE_PRESSURE_LABELS.get(pressure_level, "常规")
    narrative_hint = (
        f"本次{level_label}（{pressure_label}压力）已结算时间代价："
        f"行动受挫让你们多花了 {delta} 分钟。"
        "叙事必须写出这段拖延的具体表现，以及环境、NPC 或危险因此向前推进的迹象；"
        "不能把失败写成毫无代价，也不能直接广播分钟数或规则术语。"
    )
    if outcome == "critical_failure":
        narrative_hint += (
            " 大失败还带来实际反作用：设备/环境受损并造成更重的代价；"
            "叙事不得清晰透露本轮未获得的线索或关键名字。"
        )
    return {
        "mode": "coc",
        "kind": "time",
        "node_id": node_id,
        "outcome": outcome,
        "failure_level": outcome,
        "pressure_level": pressure_level,
        "clock_min": delta,
        "clock_before": before,
        "clock_after": int(state["clock_min"]),
        "pressure": pressure_count,
        "narrative_hint": narrative_hint,
    }
