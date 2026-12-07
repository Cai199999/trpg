"""角色面板的通用描述。

前端只按 kind 渲染，不写死 HP / 理智 / 属性：
- number：普通数值
- resource：带上限的资源条
- text：长文本
- tags：标签列表
- list：字符串列表
- table：表格（技能、法术等）
- roll：可点击的检定快捷项
- traits：特质卡片（生命周期配色、来源、剩余次数、可见性）
- hidden：仅后端使用、不下发展示
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

FIELD_KINDS = {
    "number",
    "resource",
    "text",
    "tags",
    "list",
    "table",
    "roll",
    "traits",
    "hidden",
}


@dataclass(frozen=True)
class FieldSpec:
    id: str
    label: str
    kind: str
    value: Any = None
    max_value: Any = None
    unit: str = ""
    format: str = ""
    options: tuple[dict[str, Any], ...] = ()
    hidden: bool = False
    hint: str = ""


@dataclass(frozen=True)
class SectionSpec:
    id: str
    title: str
    kind: str = "fields"  # fields / table / text
    fields: tuple[FieldSpec, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class PanelSpec:
    template: str
    title: str
    sections: tuple[SectionSpec, ...] = ()
    actions: tuple[dict[str, Any], ...] = ()
