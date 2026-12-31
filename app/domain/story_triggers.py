"""故事“异常/压力触发”通用字段与旧字段兼容层。

- 新规范字段：`hazard_triggers`（任何规则系统都可使用：SAN、压力、意志、专注等）；
- 旧字段别名：`san_triggers`（CoC 历史契约/黄金数据/前端兼容，读写等价）；
- 内核代码通过本模块读写，不再直接散落旧字段名；对外输出同时保留兼容别名。
"""

from __future__ import annotations

import copy
from typing import Any

HAZARD_TRIGGERS_FIELD = "hazard_triggers"
LEGACY_TRIGGERS_FIELD = "san_triggers"


def get_story_triggers(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    raw = data.get(HAZARD_TRIGGERS_FIELD)
    if not isinstance(raw, list):
        raw = data.get(LEGACY_TRIGGERS_FIELD)
    if not isinstance(raw, list):
        return []
    return [copy.deepcopy(item) for item in raw if isinstance(item, dict)]


def has_story_triggers(data: dict[str, Any] | None) -> bool:
    if not isinstance(data, dict):
        return False
    return HAZARD_TRIGGERS_FIELD in data or LEGACY_TRIGGERS_FIELD in data


def set_story_triggers(
    data: dict[str, Any], triggers: list[dict[str, Any]] | None
) -> dict[str, Any]:
    items = [
        copy.deepcopy(item) for item in (triggers or []) if isinstance(item, dict)
    ]
    data[HAZARD_TRIGGERS_FIELD] = items
    # 兼容旧字段：保证仍按 san_triggers 读取的黄金数据/前端/脚本行为不变。
    data[LEGACY_TRIGGERS_FIELD] = copy.deepcopy(items)
    return data
