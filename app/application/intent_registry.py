"""意图类别注册表：候选/影子/启用三态。

类别由 LLM 聚类提议 + 人工确认后写入 JSON；运行时只做软提示：
- candidate：仅记录，不进入提示；
- shadow：进入提示与统计，不改变工具可用性；
- active：可参与工具描述裁剪。
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from app.config import settings

_REGISTRY_PATH = settings.content_dir / "intents" / "categories.json"
_STATUSES = {"candidate", "shadow", "active"}


@lru_cache(maxsize=1)
def load_categories() -> tuple[dict[str, Any], ...]:
    """读取并校验类别注册表；文件缺失/损坏时返回空。"""
    try:
        data = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    categories: list[dict[str, Any]] = []
    for item in data.get("categories") or []:
        if not isinstance(item, dict):
            continue
        category_id = str(item.get("id") or "").strip()
        status = str(item.get("status") or "candidate").strip()
        if not category_id or status not in _STATUSES:
            continue
        categories.append(
            {
                "id": category_id,
                "name": str(item.get("name") or category_id)[:40],
                "description": str(item.get("description") or "")[:300],
                "status": status,
                "examples": [
                    str(example)[:120]
                    for example in item.get("examples") or []
                    if str(example).strip()
                ][:8],
                "tool_hints": [
                    str(hint)[:60]
                    for hint in item.get("tool_hints") or []
                    if str(hint).strip()
                ][:12],
                "source": str(item.get("source") or ""),
            }
        )
    return tuple(categories)


def category_ids(*, include_candidate: bool = False) -> tuple[str, ...]:
    allowed = _STATUSES if include_candidate else {"shadow", "active"}
    return tuple(item["id"] for item in load_categories() if item["status"] in allowed)


def extended_intent_labels(base_labels: tuple[str, ...]) -> tuple[str, ...]:
    """基础标签 + 影子/启用类别；保持顺序去重。"""
    labels = list(base_labels)
    for category_id in category_ids():
        if category_id not in labels:
            labels.append(category_id)
    return tuple(labels)


def is_known_intent_label(label: str, base_labels: tuple[str, ...]) -> bool:
    text = str(label or "").strip()
    return bool(text) and text in extended_intent_labels(base_labels)


def category(label: str) -> dict[str, Any] | None:
    for item in load_categories():
        if item["id"] == str(label or "").strip():
            return item
    return None


def active_tool_hints(label: str) -> tuple[str, ...] | None:
    """仅 active 类别返回工具提示；shadow/candidate 返回 None（不裁剪）。"""
    item = category(label)
    if item is None or item["status"] != "active":
        return None
    return tuple(item["tool_hints"])


def registry_payload() -> dict[str, Any]:
    return {
        "path": str(_REGISTRY_PATH),
        "count": len(load_categories()),
        "items": list(load_categories()),
    }
