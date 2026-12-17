"""规则无关的简化回合制战斗状态机。

设计目标：
- 只管理战斗参与者、先攻顺序、回合/轮次、存活与结束判定；
- 不在这里写死 CoC/DnD 的攻击、伤害或护甲规则，具体规则由规则集适配；
- 后续 DnD 复用同一状态结构，只需把先攻值/攻击与豁免结算换成 d20 规则。

参与者字段（JSON 可序列化）：
    id / name / side（party|foe）/ kind / initiative
    hp / max_hp / conditions / defeated / defeated_reason / data
"""

from __future__ import annotations

from typing import Any

SIDES = ("party", "foe")


def _initiative(combatant: dict[str, Any]) -> int:
    try:
        return int(combatant.get("initiative") or 0)
    except (TypeError, ValueError):
        return 0


def _is_alive(combatant: dict[str, Any] | None) -> bool:
    if not isinstance(combatant, dict):
        return False
    if combatant.get("defeated"):
        return False
    try:
        return int(combatant.get("hp") or 0) > 0
    except (TypeError, ValueError):
        return False


def start_encounter(
    combatants: list[dict[str, Any]], *, encounter_id: str = "combat"
) -> dict[str, Any]:
    """按先攻值降序建立战斗；同值时用 id 稳定排序。"""
    normalized: dict[str, dict[str, Any]] = {}
    for raw in combatants:
        if not isinstance(raw, dict):
            continue
        cid = str(raw.get("id") or "").strip()
        if not cid:
            raise ValueError("战斗参与者缺少 id")
        if cid in normalized:
            raise ValueError(f"战斗参与者 id 重复：{cid}")
        item = dict(raw)
        item["id"] = cid
        item["name"] = str(item.get("name") or cid)
        item["side"] = str(item.get("side") or "party")
        item["hp"] = max(0, int(item.get("hp") or 0))
        item["max_hp"] = max(item["hp"], int(item.get("max_hp") or item["hp"] or 0))
        item["conditions"] = list(item.get("conditions") or [])
        item["defeated"] = bool(item.get("defeated")) or item["hp"] <= 0
        item.setdefault("defeated_reason", "")
        item.setdefault("data", {})
        item.setdefault("defending", False)
        normalized[cid] = item
    if not normalized:
        raise ValueError("战斗至少需要一名参与者")
    order = sorted(
        normalized,
        key=lambda cid: (-_initiative(normalized[cid]), cid),
    )
    state: dict[str, Any] = {
        "id": str(encounter_id or "combat"),
        "active": True,
        "round": 1,
        "order": order,
        "turn_index": 0,
        "current_id": None,
        "combatants": normalized,
        "outcome": "",
        "ended_reason": "",
    }
    first = next((cid for cid in order if _is_alive(normalized[cid])), None)
    state["current_id"] = first
    if first is not None:
        state["turn_index"] = order.index(first)
    refresh_outcome(state)
    return state


def alive_combatants(
    state: dict[str, Any], *, side: str | None = None
) -> list[dict[str, Any]]:
    combatants = state.get("combatants") or {}
    order = state.get("order") or list(combatants)
    result: list[dict[str, Any]] = []
    for cid in order:
        item = combatants.get(cid)
        if not _is_alive(item):
            continue
        if side is not None and item.get("side") != side:
            continue
        result.append(item)
    return result


def side_has_alive(state: dict[str, Any], side: str) -> bool:
    return bool(alive_combatants(state, side=side))


def refresh_outcome(state: dict[str, Any], *, reason: str = "") -> str:
    """任一方全灭时结束战斗；返回获胜方或空串。"""
    party_alive = side_has_alive(state, "party")
    foe_alive = side_has_alive(state, "foe")
    if party_alive and foe_alive:
        state["active"] = True
        state["outcome"] = ""
        return ""
    state["active"] = False
    state["current_id"] = None
    if party_alive and not foe_alive:
        outcome = "party"
        default_reason = "foes_defeated"
    elif foe_alive and not party_alive:
        outcome = "foe"
        default_reason = "party_defeated"
    else:
        outcome = "draw"
        default_reason = "all_defeated"
    state["outcome"] = outcome
    state["ended_reason"] = str(reason or default_reason)
    return outcome


def find_combatant(
    state: dict[str, Any], key: str
) -> dict[str, Any] | None:
    """按 id、名称或去掉前缀的 id 查找参与者（大小写不敏感）。"""
    combatants = state.get("combatants") or {}
    raw = str(key or "").strip()
    if not raw:
        return None
    if raw in combatants:
        return combatants[raw]
    folded = raw.casefold()
    for cid, item in combatants.items():
        if str(cid).casefold() == folded:
            return item
        if str(item.get("name") or "").casefold() == folded:
            return item
        if ":" in str(cid) and str(cid).split(":", 1)[1].casefold() == folded:
            return item
    return None


def current_combatant(state: dict[str, Any]) -> dict[str, Any] | None:
    if not state.get("active"):
        return None
    current_id = str(state.get("current_id") or "")
    item = (state.get("combatants") or {}).get(current_id)
    return item if _is_alive(item) else None


def advance_turn(state: dict[str, Any]) -> dict[str, Any]:
    """推进到下一名存活参与者；越过末尾时轮次 +1。"""
    previous = str(state.get("current_id") or "")
    if not state.get("active"):
        return {
            "previous": previous,
            "current": None,
            "round": int(state.get("round") or 1),
            "round_advanced": False,
            "ended": True,
        }
    order = list(state.get("order") or [])
    combatants = state.get("combatants") or {}
    if not order:
        refresh_outcome(state)
        return {
            "previous": previous,
            "current": None,
            "round": int(state.get("round") or 1),
            "round_advanced": False,
            "ended": True,
        }
    try:
        current_index = int(state.get("turn_index") or 0)
    except (TypeError, ValueError):
        current_index = 0
    if current_index not in range(len(order)):
        current_index = 0
    for step in range(1, len(order) + 1):
        raw_index = current_index + step
        index = raw_index % len(order)
        item = combatants.get(order[index])
        if not _is_alive(item):
            continue
        wrapped = raw_index >= len(order)
        if wrapped:
            state["round"] = int(state.get("round") or 1) + 1
        state["turn_index"] = index
        state["current_id"] = order[index]
        return {
            "previous": previous,
            "current": order[index],
            "round": int(state.get("round") or 1),
            "round_advanced": wrapped,
            "ended": False,
        }
    refresh_outcome(state)
    return {
        "previous": previous,
        "current": None,
        "round": int(state.get("round") or 1),
        "round_advanced": False,
        "ended": True,
    }


def set_hp(combatant: dict[str, Any], hp: int) -> int:
    maximum = int(combatant.get("max_hp") or 0)
    value = max(0, int(hp))
    if maximum > 0:
        value = min(maximum, value)
    combatant["hp"] = value
    return value


def mark_defeated(
    combatant: dict[str, Any], *, reason: str = "defeated", hp: int | None = None
) -> None:
    if hp is not None:
        set_hp(combatant, hp)
    elif int(combatant.get("hp") or 0) > 0:
        combatant["hp"] = 0
    combatant["defeated"] = True
    combatant["defeated_reason"] = reason
    combatant["defending"] = False


def end_encounter(
    state: dict[str, Any], *, outcome: str = "ended", reason: str = ""
) -> None:
    state["active"] = False
    state["outcome"] = str(outcome or "ended")
    state["ended_reason"] = str(reason or "")
    state["current_id"] = None


def combat_summary(state: dict[str, Any] | None) -> dict[str, Any]:
    """给上下文/事件用的简洁战斗摘要；不包含内部规则数据。"""
    if not isinstance(state, dict) or not state.get("combatants"):
        return {}
    combatants = state.get("combatants") or {}
    order = list(state.get("order") or combatants.keys())
    rows = []
    for cid in order:
        item = combatants.get(cid)
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "id": cid,
                "name": item.get("name", cid),
                "side": item.get("side", "party"),
                "kind": item.get("kind", "npc"),
                "hp": int(item.get("hp") or 0),
                "max_hp": int(item.get("max_hp") or 0),
                "conditions": list(item.get("conditions") or []),
                "defeated": bool(item.get("defeated")),
                "defeated_reason": str(item.get("defeated_reason") or ""),
                "defending": bool(item.get("defending")),
            }
        )
    current_id = str(state.get("current_id") or "")
    current = combatants.get(current_id) if current_id else None
    return {
        "id": str(state.get("id") or ""),
        "active": bool(state.get("active")),
        "round": int(state.get("round") or 1),
        "current_id": current_id,
        "current_name": str((current or {}).get("name") or ""),
        "order": order,
        "combatants": rows,
        "outcome": str(state.get("outcome") or ""),
        "ended_reason": str(state.get("ended_reason") or ""),
    }
