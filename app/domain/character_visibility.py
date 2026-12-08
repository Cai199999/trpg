"""角色库可见性：房间内新建角色只在所属房间可见。

- `origin=room`：等待区/房间内新建，未保留前不进入账号角色库；
- 当前房间仍可见（通过 RoomCharacter 关联）；
- 赛后保留后 `origin=retained`，在所有地方可见。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def visible_characters(
    characters: Iterable[Any],
    room_character_ids: Iterable[int] | None = None,
) -> list[Any]:
    linked = {int(item) for item in (room_character_ids or ()) if item is not None}
    visible: list[Any] = []
    for character in characters:
        origin = str(getattr(character, "origin", "") or "")
        if origin != "room":
            visible.append(character)
            continue
        if int(getattr(character, "id", 0) or 0) in linked:
            visible.append(character)
    return visible
