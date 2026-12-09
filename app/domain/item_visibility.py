"""公共道具的“相关角色”可见性。

边界：
- 只处理公共容器；个人道具仍按 owner_profile_id 隔离；
- 关键道具绑定 node_id 时，只对该节点的参与者可见；
- 没有参与者记录（旧数据/无节点道具）时保持全队可见，避免误藏；
- 这里只做纯函数，不碰数据库。
"""

from __future__ import annotations

from typing import Any


def item_capacity(pack: Any, key: str, default: int) -> int:
    """内容包级道具容量；没有配置时回退全局默认。"""
    policy = getattr(pack, "item_policy", None) if pack is not None else None
    if not isinstance(policy, dict):
        return int(default)
    try:
        return max(1, int(policy.get(key, default)))
    except (TypeError, ValueError):
        return int(default)


def record_clue_participant(
    state: dict[str, Any], clue_id: str | None, profile_id: int | None
) -> None:
    """记录线索的发现者；公共关键道具按线索收口可见性。"""
    if not clue_id or not profile_id:
        return
    participants = dict(state.get("clue_participants") or {})
    ids = {
        int(item)
        for item in (participants.get(clue_id) or [])
        if isinstance(item, (int, str)) and str(item).isdigit()
    }
    ids.add(int(profile_id))
    participants[clue_id] = sorted(ids)
    state["clue_participants"] = participants


def clue_participants(state: dict[str, Any], clue_id: str) -> set[int] | None:
    participants = state.get("clue_participants") or {}
    if clue_id not in participants:
        return None
    return {
        int(item)
        for item in (participants.get(clue_id) or [])
        if isinstance(item, (int, str)) and str(item).isdigit()
    }


def record_node_participant(
    state: dict[str, Any], node_id: str, profile_id: int | None
) -> None:
    """节点结算时记录参与角色；用于后续公共关键道具可见性。"""
    if not node_id or not profile_id:
        return
    participants = dict(state.get("node_participants") or {})
    ids = {
        int(item)
        for item in (participants.get(node_id) or [])
        if isinstance(item, (int, str)) and str(item).isdigit()
    }
    ids.add(int(profile_id))
    participants[node_id] = sorted(ids)
    state["node_participants"] = participants


def node_participants(state: dict[str, Any], node_id: str) -> set[int] | None:
    participants = state.get("node_participants") or {}
    if node_id not in participants:
        return None
    return {
        int(item)
        for item in (participants.get(node_id) or [])
        if isinstance(item, (int, str)) and str(item).isdigit()
    }


def public_item_visible(
    state: dict[str, Any],
    node_id: str | None,
    profile_id: int | None,
    clue_id: str | None = None,
) -> bool:
    """公共道具是否对该角色可见。

    绑定 clue_id 时优先按线索发现者收口；没有线索参与记录时回退节点规则。
    """
    if clue_id:
        participants = clue_participants(state, str(clue_id))
        if participants is not None:
            if profile_id is None:
                return False
            return int(profile_id) in participants
    if not node_id:
        return True
    participants = node_participants(state, str(node_id))
    if participants is None:
        # 旧数据或未记录参与者的节点：保持全队可见。
        return True
    if profile_id is None:
        return False
    return int(profile_id) in participants
