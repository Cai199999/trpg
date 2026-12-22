"""测试侧公共构造器。"""

from __future__ import annotations

import copy
from typing import Any

from app.infrastructure.content.loader import ContentPackLoader


def inline_character(
    pack_id: str = "custom_lighthouse",
    pregen_id: str = "reporter",
    *,
    name: str | None = None,
    updates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造生成式故事可用的自带角色卡（不依赖预设角色池）。"""
    sheet = copy.deepcopy(ContentPackLoader().get(pack_id).pregen(pregen_id).sheet)
    if name:
        sheet["name"] = name
    if updates:
        sheet.update(copy.deepcopy(updates))
    return {"source": "inline", "sheet": sheet}
