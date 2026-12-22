"""筹备阶段候选角色的可见性投影。

故事筹备 Agent 可按需调用角色 Agent 生成候选角色（故事 + 暗线）：
- 角色故事对所有房间成员可见；
- 角色暗线只对 KP 可见，或在全部玩家进入准备状态后对选用该角色的
  对应玩家可见；其他玩家始终不可见；
- 完整角色卡仅保存在服务端房间状态中，不下发到前端视图。
"""

from __future__ import annotations

from typing import Any


def all_players_ready(members: list[Any]) -> bool:
    """所有非主持人成员都已准备（至少有一名玩家）。

    兼容 ORM RoomMember 对象与视图 dict。
    """
    players: list[Any] = []
    for member in members or []:
        is_gm = (
            member.get("is_gm")
            if isinstance(member, dict)
            else getattr(member, "role", "") == "gm"
        )
        if is_gm:
            continue
        players.append(member)
    if not players:
        return False

    def _ready(member: Any) -> bool:
        return bool(
            member.get("ready")
            if isinstance(member, dict)
            else getattr(member, "ready", False)
        )

    return all(_ready(member) for member in players)


def prep_character_view(
    item: dict[str, Any],
    *,
    viewer_profile_id: int | None,
    is_kp: bool,
    players_all_ready: bool,
) -> dict[str, Any]:
    selected_by = item.get("selected_by_profile_id")
    secret_line = str(item.get("secret_line") or "")
    can_see_secret = bool(secret_line) and (
        is_kp
        or (
            players_all_ready
            and viewer_profile_id is not None
            and selected_by is not None
            and int(selected_by) == int(viewer_profile_id)
        )
    )
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "occupation": str(item.get("occupation") or ""),
        "story": str(item.get("story") or ""),
        "has_secret": bool(secret_line),
        "secret_line": secret_line if can_see_secret else "",
        "secret_visible": can_see_secret,
        "selected_by_profile_id": selected_by,
        "created_at": item.get("created_at"),
        "source": str(item.get("source") or ""),
    }


def visible_prep_characters(
    items: list[dict[str, Any]] | None,
    *,
    viewer_profile_id: int | None,
    is_kp: bool,
    players_all_ready: bool,
) -> list[dict[str, Any]]:
    return [
        prep_character_view(
            item,
            viewer_profile_id=viewer_profile_id,
            is_kp=is_kp,
            players_all_ready=players_all_ready,
        )
        for item in (items or [])
        if isinstance(item, dict)
    ]
