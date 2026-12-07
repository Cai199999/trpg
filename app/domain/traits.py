"""角色特质：统一 schema、叠加策略与生命周期。

边界：
- 特质只绑定角色，存储在角色卡 `traits` 列表；
- 特质可以携带属性效果，效果与特质同生共死；
- 这里只做纯函数，不碰数据库、不调用模型；
- `adventures:N` 在冒险结束时递减，`until_event:<id>` 由引擎事件移除，
  `permanent` 不自动过期。
"""

from __future__ import annotations

import re
from typing import Any

SCOPE_PERMANENT = "permanent"
SCOPE_ADVENTURES = "adventures"
SCOPE_EVENT = "until_event"

STACK_IGNORE = "ignore"
STACK_REPLACE = "replace"
STACK_STACK = "stack"
STACK_MAX = "max"


def slugify(name: str) -> str:
    text = re.sub(r"[^0-9a-zA-Z_一-鿿]+", "_", str(name or "").strip())
    return text.strip("_").lower() or "trait"


def normalize_scope(scope: Any, *, adventures: Any = None, event: Any = None) -> str:
    """把 scope 归一成 permanent / adventures:N / until_event:<id>。"""
    text = str(scope or "").strip()
    if text == SCOPE_PERMANENT:
        return SCOPE_PERMANENT
    if text.startswith(f"{SCOPE_ADVENTURES}:"):
        try:
            count = max(1, int(text.split(":", 1)[1]))
        except (TypeError, ValueError):
            count = 1
        return f"{SCOPE_ADVENTURES}:{count}"
    if text.startswith(f"{SCOPE_EVENT}:"):
        event_id = text.split(":", 1)[1].strip()
        if event_id:
            return f"{SCOPE_EVENT}:{event_id}"
    if adventures is not None:
        try:
            count = max(1, int(adventures))
        except (TypeError, ValueError):
            count = 1
        return f"{SCOPE_ADVENTURES}:{count}"
    if event:
        return f"{SCOPE_EVENT}:{str(event).strip()}"
    return SCOPE_PERMANENT


def scope_label(scope: str) -> str:
    text = str(scope or "")
    if text == SCOPE_PERMANENT:
        return "永久"
    if text.startswith(f"{SCOPE_ADVENTURES}:"):
        return f"还剩 {text.split(':', 1)[1]} 次冒险"
    if text.startswith(f"{SCOPE_EVENT}:"):
        return f"直到事件 {text.split(':', 1)[1]}"
    return text or "未知"


def normalize_trait(
    raw: dict[str, Any],
    *,
    source_type: str = "",
    source_id: str = "",
    turn_id: str = "",
) -> dict[str, Any]:
    """把工具参数归一成权威 trait 记录；不在这里应用效果。"""
    name = str(raw.get("name") or raw.get("trait_id") or "").strip()
    trait_id = str(raw.get("trait_id") or "").strip() or slugify(name)
    scope = normalize_scope(
        raw.get("scope"),
        adventures=raw.get("adventures"),
        event=raw.get("until_event") or raw.get("removal_event"),
    )
    effects = [
        dict(item) for item in (raw.get("effects") or []) if isinstance(item, dict)
    ]
    return {
        "trait_id": trait_id,
        "name": name or trait_id,
        "source_type": str(raw.get("source_type") or source_type or "story_event"),
        "source_id": str(raw.get("source_id") or source_id or ""),
        "scope": scope,
        "effects": effects,
        "visibility": str(raw.get("visibility") or "owner"),
        "stacking": str(raw.get("stacking") or STACK_IGNORE),
        "max_stacks": max(1, int(raw.get("max_stacks") or 1)),
        "stacks": 1,
        "turn_id": str(turn_id or ""),
        # 应用成功后由 TraitService 写入；用于按 trait_id 整体回滚。
        "applied_effects": [],
    }


def get_traits(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    traits = sheet.get("traits")
    if not isinstance(traits, list):
        return []
    return [item for item in traits if isinstance(item, dict)]


def set_traits(sheet: dict[str, Any], traits: list[dict[str, Any]]) -> None:
    sheet["traits"] = [dict(item) for item in traits if isinstance(item, dict)]


def find_trait(sheet: dict[str, Any], trait_id: str) -> dict[str, Any] | None:
    for trait in get_traits(sheet):
        if str(trait.get("trait_id")) == str(trait_id):
            return trait
    return None


def merge_trait(
    traits: list[dict[str, Any]], incoming: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """按 stacking 合并；返回 (新列表, 动作, 生效记录)。

    动作：
    - added：新增；
    - ignored：同 id 已存在且策略为 ignore / 达到 max；
    - replaced：替换旧记录（调用方负责回滚旧效果）；
    - stacked：叠加层数并再次应用效果。
    """
    trait_id = str(incoming.get("trait_id") or "")
    result = [dict(item) for item in traits]
    for index, existing in enumerate(result):
        if str(existing.get("trait_id")) != trait_id:
            continue
        stacking = str(incoming.get("stacking") or STACK_IGNORE)
        if stacking == STACK_REPLACE:
            result[index] = incoming
            return result, "replaced", existing
        if stacking in {STACK_STACK, STACK_MAX}:
            stacks = int(existing.get("stacks") or 1)
            limit = int(incoming.get("max_stacks") or existing.get("max_stacks") or 1)
            if stacking == STACK_MAX or stacks >= limit:
                return result, "ignored", existing
            updated = dict(existing)
            updated["stacks"] = stacks + 1
            updated["effects"] = list(existing.get("effects") or []) + list(
                incoming.get("effects") or []
            )
            result[index] = updated
            return result, "stacked", updated
        return result, "ignored", existing
    result.append(incoming)
    return result, "added", incoming


def expire_after_adventure(
    traits: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """冒险结束：adventures:N 递减，归零则移除；其他 scope 保留。"""
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for trait in traits:
        record = dict(trait)
        scope = str(record.get("scope") or "")
        if scope.startswith(f"{SCOPE_ADVENTURES}:"):
            try:
                remaining = int(scope.split(":", 1)[1])
            except (TypeError, ValueError):
                remaining = 1
            remaining -= 1
            if remaining <= 0:
                removed.append(record)
                continue
            record["scope"] = f"{SCOPE_ADVENTURES}:{remaining}"
        kept.append(record)
    return kept, removed


def expire_for_event(
    traits: list[dict[str, Any]], event_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """触发事件时移除 until_event:<id> 特质。"""
    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for trait in traits:
        scope = str(trait.get("scope") or "")
        if scope == f"{SCOPE_EVENT}:{event_id}":
            removed.append(dict(trait))
        else:
            kept.append(dict(trait))
    return kept, removed


def public_trait(trait: dict[str, Any]) -> dict[str, Any]:
    """展示用：隐藏内部回滚账本。"""
    return {
        "trait_id": trait.get("trait_id"),
        "name": trait.get("name"),
        "scope": trait.get("scope"),
        "scope_label": scope_label(str(trait.get("scope") or "")),
        "effects": list(trait.get("effects") or []),
        "stacks": int(trait.get("stacks") or 1),
        "visibility": trait.get("visibility") or "owner",
    }
