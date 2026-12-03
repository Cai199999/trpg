"""自定义 d100 家族的共用逻辑。"""

from __future__ import annotations

from typing import Any

# 与重构前 DEMO_CHARACTER 保持一致，保证旧演示与测试的行为不变。
DEFAULT_CHARACTER: dict[str, Any] = {
    "name": "记者",
    "hp": 12,
    "max_hp": 12,
    "sanity": 55,
    "max_sanity": 55,
    "attributes": {"str": 12, "dex": 12, "int": 13, "con": 11, "cha": 12},
    "skills": {
        "athletics": 95,
        "investigation": 95,
        "occult": 95,
        "listen": 50,
    },
    "inventory": ["笔记本", "手电"],
    "story": "你是一名地方记者，为了追查守塔人失踪案来到岛上。",
}


def clone_default_character() -> dict[str, Any]:
    import copy

    return copy.deepcopy(DEFAULT_CHARACTER)


def active_sheet(room_character: Any) -> dict[str, Any]:
    """优先读实时状态；旧数据没有 state_json 时回退冻结快照。"""
    if room_character is None:
        return clone_default_character()
    return dict(
        room_character.state_json
        or room_character.snapshot_json
        or clone_default_character()
    )
