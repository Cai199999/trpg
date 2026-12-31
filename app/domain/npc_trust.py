"""通用 NPC 信任/行为策略辅助函数（规则系统中立）。"""

from __future__ import annotations

from typing import Any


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
