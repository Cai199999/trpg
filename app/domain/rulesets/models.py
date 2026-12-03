"""规则引擎共用的数据结构。

这些类型是引擎与上层（应用、工具、API、前端面板）之间的契约：
- 引擎只返回结构化结果，不直接写数据库；
- 事件落库、可见性过滤由应用层负责；
- 所有 dataclass 尽量保持可 JSON 序列化（asdict 即可）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RuleSetDescriptor:
    """规则系统的静态描述，用于目录、版本解析和许可展示。"""

    id: str
    name: str
    version: str
    engine_key: str
    family: str  # coc / dnd / custom
    character_schema_version: str
    status: str = "active"
    license_name: str = ""
    license_url: str = ""
    attribution: str = ""
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckRequest:
    """一次检定的输入。

    kind 由规则系统解释，例如：
    - CoC：skill / characteristic / sanity / opposed / attack
    - DnD：ability / save / attack / spell
    - 自定义：skill / attribute / custom
    """

    kind: str
    actor_id: int | str | None = None
    target_key: str = ""
    difficulty: str = "regular"
    dc: int | None = None
    advantage: str = "normal"  # normal / advantage / disadvantage
    bonus_dice: int = 0
    penalty_dice: int = 0
    opponent: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Effect:
    """对角色状态的结构化修改，例如 hp-3、sanity-5、spell_slot-1。"""

    kind: str
    target: str
    value: int | str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    success: bool
    degree: str
    rolls: tuple[int, ...]
    total: int
    target: int | None
    detail: str
    effects: tuple[Effect, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EffectResult:
    actor: dict[str, Any]
    applied: tuple[Effect, ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    events: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    field: str
    message: str
    severity: str = "error"  # error / warning


@dataclass(frozen=True)
class ValidationReport:
    ok: bool
    issues: tuple[ValidationIssue, ...] = ()
    normalized: dict[str, Any] | None = None
    report_version: str = "1.0"
