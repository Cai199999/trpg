"""预设故事角色池：只属于预设故事，并且每个故事/房间各自独立快照。"""

from __future__ import annotations

import copy
from typing import Any


def _background_text(sheet: dict[str, Any]) -> str:
    background = sheet.get("background")
    if isinstance(background, dict):
        return str(
            background.get("personal_description")
            or background.get("ideology")
            or ""
        )
    if isinstance(background, str):
        return background
    return str(sheet.get("story") or "")


def build_preset_pool(
    pack: Any, module_id: str | None, story_source: str
) -> list[dict[str, Any]]:
    """为预设故事构造独立角色池快照；生成式故事永远返回空池。

    只收录显式声明属于当前 story（module_id）的预设角色，避免不同故事共享。
    """
    if str(story_source or "") != "preset":
        return []
    module = str(module_id or "")
    if not module or module.startswith("generated_"):
        return []
    pregens = getattr(pack, "pregens", None)
    if not isinstance(pregens, dict):
        return []
    pool: list[dict[str, Any]] = []
    for key, pregen in pregens.items():
        module_ids = {str(item) for item in (getattr(pregen, "module_ids", ()) or ())}
        if module not in module_ids:
            continue
        sheet = copy.deepcopy(getattr(pregen, "sheet", {}) or {})
        pool.append(
            {
                "id": str(key),
                "name": str(
                    getattr(pregen, "name", "")
                    or sheet.get("name", "")
                    or key
                ),
                "occupation": str(
                    sheet.get("occupation") or sheet.get("class") or ""
                ),
                "background": _background_text(sheet),
                "avatar": str(sheet.get("avatar") or ""),
                "sheet": sheet,
            }
        )
    return pool


def public_preset_pool(pool: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """前端可见的预览字段；完整角色卡不下发客户端。"""
    return [
        {
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or ""),
            "occupation": str(item.get("occupation") or ""),
            "background": str(item.get("background") or ""),
            "avatar": str(item.get("avatar") or ""),
        }
        for item in (pool or [])
        if isinstance(item, dict) and str(item.get("id") or "")
    ]


def preset_pool_ids(pool: list[dict[str, Any]] | None) -> set[str]:
    return {
        str(item.get("id") or "")
        for item in (pool or [])
        if isinstance(item, dict) and str(item.get("id") or "")
    }
