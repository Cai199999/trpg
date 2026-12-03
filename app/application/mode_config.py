"""三套模式的共享配置：大厅、角色创建与匹配共用。"""

from __future__ import annotations

from typing import Any

MODE_CONFIG: dict[str, dict[str, Any]] = {
    "coc": {
        "ruleset_id": "coc7e",
        "content_pack_hint": "core_coc7e",
        "title": "CoC 大厅",
        "background": "coc",
        "tags": ["宇宙恐怖", "调查", "理智", "d100"],
        "graveyard": False,
        "label": "CoC",
    },
    "dnd": {
        "ruleset_id": "dnd5e_srd",
        "content_pack_hint": "core_dnd5e_srd",
        "title": "DnD 大厅",
        "background": "dnd",
        "tags": ["奇幻", "地城", "战斗", "d20"],
        "graveyard": True,
        "label": "DnD",
    },
    "custom": {
        "ruleset_id": "custom_d100",
        "content_pack_hint": "custom_lighthouse",
        "title": "自定义大厅",
        "background": "custom",
        "tags": ["灯塔", "雨夜", "版本化", "d100"],
        "graveyard": True,
        "label": "自定义",
    },
}
