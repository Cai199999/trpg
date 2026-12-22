"""房间角色完善度判断：待添加占位角色与未创建角色。"""

from __future__ import annotations

from typing import Any

PENDING_CHARACTER_FLAG = "_pending_character"
PENDING_CHARACTER_LABEL = "待确认角色"
INCOMPLETE_CHARACTER_LABEL = "未创建角色"


def pending_placeholder_sheet() -> dict[str, Any]:
    """加号占位角色卡：等待房主/玩家后续补全，不占用任何真实角色。"""
    return {
        PENDING_CHARACTER_FLAG: True,
        "name": "",
        "occupation": "",
        "avatar": None,
    }


def is_pending_character_sheet(sheet: dict[str, Any] | None) -> bool:
    if not isinstance(sheet, dict):
        return True
    if bool(sheet.get(PENDING_CHARACTER_FLAG)):
        return True
    return not str(sheet.get("name") or "").strip()


def is_character_incomplete(
    room_character: Any, sheet: dict[str, Any] | None = None
) -> bool:
    """房间角色是否仍为占位/未创建状态（缺角色卡或角色卡未命名）。"""
    if room_character is None and sheet is None:
        return True
    if sheet is None:
        sheet = (
            getattr(room_character, "state_json", None)
            or getattr(room_character, "snapshot_json", None)
            or {}
        )
    return is_pending_character_sheet(sheet)
