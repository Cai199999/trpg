"""RuleSet 协议。

领域层只依赖这些方法；具体规则系统在 app/rulesets/ 下实现。
应用层按 room 上锁定的 ruleset_id + ruleset_version 解析出唯一引擎。
"""

from __future__ import annotations

from typing import Any, Protocol, Sequence, runtime_checkable

from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import (
    CheckRequest,
    CheckResult,
    Effect,
    EffectResult,
    RuleSetDescriptor,
    ValidationReport,
)
from app.domain.rulesets.panels import PanelSpec
from app.domain.rulesets.tools import ToolSpec


@runtime_checkable
class RuleSet(Protocol):
    descriptor: RuleSetDescriptor

    def character_schema(self) -> dict[str, Any]: ...

    def validate_character(
        self,
        sheet: dict[str, Any],
        *,
        pack: Any = None,
        level_band: tuple[int, int] | None = None,
    ) -> ValidationReport: ...

    def initial_character(
        self,
        *,
        pregen: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        pack: Any = None,
    ) -> dict[str, Any]: ...

    def validate_run_sheet(
        self, run_sheet: dict[str, Any], *, pack: Any = None
    ) -> ValidationReport: ...

    def initial_state(
        self, run_sheet: dict[str, Any], *, party: Sequence[dict[str, Any]] = ()
    ) -> dict[str, Any]: ...

    def resolve_check(
        self, request: CheckRequest, actor: dict[str, Any], rng: DiceRng
    ) -> CheckResult: ...

    def apply_effects(
        self, actor: dict[str, Any], effects: Sequence[Effect], ctx: Any = None
    ) -> EffectResult: ...

    def build_panel(
        self,
        sheet: dict[str, Any],
        *,
        state: dict[str, Any],
        viewer: str = "player",
    ) -> PanelSpec: ...

    def tool_specs(self, *, pack: Any = None) -> Sequence[ToolSpec]: ...

    def prompt_fragment(
        self,
        *,
        module: Any,
        scene: dict[str, Any],
        state: dict[str, Any],
        mode: str,
    ) -> str: ...
