"""三套模式的共享配置：大厅、角色创建与匹配共用。"""

from __future__ import annotations

from typing import Any

MODE_BY_RULESET = {
    "coc7e": "coc",
    "dnd5e_srd": "dnd",
    "custom_d100": "custom",
    "d100_core": "custom",
}

AGENT_BACKGROUNDS = {
    "coc": (
        "你是宇宙恐怖调查故事的 KP：默认基调是秘密、线索、理智压力、"
        "不可名状的存在与代价；不要默认写成英雄奇幻或轻松冒险。"
    ),
    "dnd": (
        "你是英雄奇幻冒险的 DM：默认基调是探索、战斗、魔法、宝物、"
        "阵营冲突与英雄选择；不要默认写成悬疑或宇宙恐怖。"
    ),
    "custom": (
        "你是自定义 d100 故事的 GM：以房间标签、角色背景与已发生事实为锚点，"
        "不要套用其他规则书的默认基调。"
    ),
}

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
        "tags": ["悬疑", "角色驱动", "调查", "d100"],
        "graveyard": True,
        "label": "自定义",
    },
}


def default_eval_ruleset_id() -> str:
    """评测/试玩/回归未显式指定规则集时的默认规则 id（来自配置的默认模式）。"""
    from app.config import settings

    mode = str(getattr(settings, "default_eval_mode", "") or "").strip()
    config = MODE_CONFIG.get(mode)
    if not isinstance(config, dict):
        config = next(iter(MODE_CONFIG.values()))
    return str(config["ruleset_id"])
