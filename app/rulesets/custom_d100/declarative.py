"""自定义 d100 声明式规则引擎（v3，数据驱动最小版）。

规则数据来自 JSON 配置：
- 属性（attributes）：角色 schema/初稿/面板字段；
- 检定（check）：骰子表达式、目标公式、成功/大成功/大失败公式；
- 状态资源（resources）与效果公式（effects）：字段别名、delta/set 公式与上下限；
- 工具与提示片段由配置声明，不在引擎中硬编码规则分支。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Sequence

from app.domain.ruleset_profiles import capabilities_for_ruleset
from app.domain.rulesets.declarative import (
    DeclarativeFormulaError,
    evaluate_formula,
)
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import (
    CheckRequest,
    CheckResult,
    Effect,
    EffectResult,
    RuleSetDescriptor,
    ValidationIssue,
    ValidationReport,
)
from app.domain.rulesets.panels import FieldSpec, PanelSpec, SectionSpec
from app.domain.rulesets.tools import ToolSpec
from app.rulesets.custom_d100.v1 import CustomD100V1

DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "content"
    / "declarative"
    / "custom_d100_v3.json"
)


def _load_config(
    config: dict[str, Any] | None = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    if isinstance(config, dict):
        return copy.deepcopy(config)
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    return json.loads(path.read_text(encoding="utf-8"))


class DeclarativeRuleSet(CustomD100V1):
    """声明式规则引擎：规则行为由配置表达，SPI 保持不变。"""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        *,
        config_path: str | Path | None = None,
    ) -> None:
        self.config = _load_config(config, config_path)
        check = self.config.get("check") if isinstance(self.config.get("check"), dict) else {}
        attributes = self.config.get("attributes") if isinstance(self.config.get("attributes"), list) else []
        resources = self.config.get("resources") if isinstance(self.config.get("resources"), list) else []
        self.descriptor = RuleSetDescriptor(
            id="custom_d100",
            name=str(self.config.get("display_name") or "自定义 d100（声明式）"),
            version=str(self.config.get("version") or "3.0"),
            engine_key=str(self.config.get("engine_key") or "custom_d100_declarative"),
            family="custom",
            character_schema_version=str(
                self.config.get("character_schema_version") or "3.0"
            ),
            license_name="LicenseRef-Original",
            attribution="trpg-agent 原创规则与声明式配置。",
            capabilities=tuple(
                dict.fromkeys(
                    (*capabilities_for_ruleset("custom_d100"), "declarative")
                )
            ),
        )
        self.check_config = check
        self.attribute_specs: dict[str, dict[str, Any]] = {
            str(item.get("id")): dict(item)
            for item in attributes
            if isinstance(item, dict) and item.get("id")
        }
        self.resource_specs: dict[str, dict[str, Any]] = {
            str(item.get("id")): dict(item)
            for item in resources
            if isinstance(item, dict) and item.get("id")
        }
        self.attribute_order = list(self.attribute_specs)
        self.resource_order = list(self.resource_specs)
        self.effect_config = (
            dict(self.config.get("effects") or {})
            if isinstance(self.config.get("effects"), dict)
            else {}
        )

    # ---- 角色卡 ----

    def character_schema(self) -> dict[str, Any]:
        required = ["name", *self.resource_order]
        properties: dict[str, Any] = {
            "name": {"type": "string", "minLength": 1},
            "attributes": {
                "type": "object",
                "properties": {
                    key: {"type": "integer"}
                    for key in self.attribute_order
                },
            },
            "skills": {"type": "object"},
            "inventory": {"type": "array"},
            "story": {"type": "string"},
        }
        for resource_id, spec in self.resource_specs.items():
            properties[resource_id] = {"type": "integer", "minimum": 0}
            required.append(resource_id)
            max_field = str(spec.get("max_field") or "")
            if max_field:
                properties[max_field] = {"type": "integer", "minimum": 1}
                required.append(max_field)
        return {"type": "object", "required": sorted(set(required)), "properties": properties}

    def validate_character(
        self,
        sheet: dict[str, Any],
        *,
        pack: Any = None,
        level_band: tuple[int, int] | None = None,
    ) -> ValidationReport:
        issues: list[ValidationIssue] = []
        if not str(sheet.get("name", "")).strip():
            issues.append(ValidationIssue("NAME_REQUIRED", "name", "角色名不能为空"))
        for resource_id, spec in self.resource_specs.items():
            value = sheet.get(resource_id)
            if not isinstance(value, int) or value < 0:
                issues.append(
                    ValidationIssue(
                        "RESOURCE_INVALID",
                        resource_id,
                        f"{resource_id} 必须是非负整数",
                    )
                )
            max_field = str(spec.get("max_field") or "")
            if max_field:
                maximum = sheet.get(max_field)
                if not isinstance(maximum, int) or maximum < 1:
                    issues.append(
                        ValidationIssue(
                            "MAX_RESOURCE_INVALID",
                            max_field,
                            f"{max_field} 必须是正整数",
                        )
                    )
                elif isinstance(value, int) and value > maximum:
                    issues.append(
                        ValidationIssue(
                            "RESOURCE_OVERFLOW",
                            resource_id,
                            f"{resource_id} 不能超过 {max_field}",
                        )
                    )
        attributes = sheet.get("attributes")
        if attributes is not None and not isinstance(attributes, dict):
            issues.append(
                ValidationIssue("TYPE_INVALID", "attributes", "attributes 必须是对象")
            )
        for field in ("skills",):
            if not isinstance(sheet.get(field, {}), dict):
                issues.append(
                    ValidationIssue("TYPE_INVALID", field, f"{field} 必须是对象")
                )
        if not isinstance(sheet.get("inventory", []), list):
            issues.append(
                ValidationIssue("TYPE_INVALID", "inventory", "inventory 必须是数组")
            )
        return ValidationReport(ok=not issues, issues=tuple(issues))

    def _default_character(self) -> dict[str, Any]:
        resources: dict[str, Any] = {}
        for resource_id, spec in self.resource_specs.items():
            initial = int(spec.get("initial", 0) or 0)
            resources[resource_id] = initial
            max_field = str(spec.get("max_field") or "")
            if max_field:
                resources[max_field] = int(spec.get("max_initial", initial) or initial)
        attributes = {
            key: int(spec.get("default", 10) or 0)
            for key, spec in self.attribute_specs.items()
        }
        return {
            "name": "无名旅人",
            **resources,
            "attributes": attributes,
            "skills": {},
            "inventory": [],
            "story": "",
        }

    def initial_character(
        self,
        *,
        pregen: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        pack: Any = None,
    ) -> dict[str, Any]:
        base = copy.deepcopy(pregen) if isinstance(pregen, dict) and pregen else self._default_character()
        attributes = dict(base.get("attributes") or {})
        for key, spec in self.attribute_specs.items():
            attributes.setdefault(key, int(spec.get("default", 10) or 0))
        base["attributes"] = attributes
        for resource_id, spec in self.resource_specs.items():
            initial = int(spec.get("initial", 0) or 0)
            base.setdefault(resource_id, initial)
            max_field = str(spec.get("max_field") or "")
            if max_field:
                base.setdefault(max_field, int(spec.get("max_initial", initial) or initial))
        base.setdefault("skills", {})
        base.setdefault("inventory", [])
        base.setdefault("story", "")
        return base

    # ---- 检定 ----

    def resolve_check(
        self, request: CheckRequest, actor: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        cfg = self.check_config
        dice_expr = str(cfg.get("dice") or "1d100")
        default_skill = str(cfg.get("default_skill") or "investigation")
        skill = request.target_key or default_skill
        skill_value = int(
            (actor.get("skills") or {}).get(
                skill, int(cfg.get("default_skill_target", 30) or 30)
            )
        )
        attr_default = 10
        if skill in self.attribute_specs:
            attr_default = int(self.attribute_specs[skill].get("default", 10) or 0)
        attribute_value = int(
            (actor.get("attributes") or {}).get(skill, attr_default)
        )
        tiers = cfg.get("difficulty_tiers")
        tiers = tiers if isinstance(tiers, dict) else {}
        try:
            tier = float(tiers.get(request.difficulty, 1.0))
        except (TypeError, ValueError):
            tier = 1.0
        dc = request.dc if request.dc is not None else int(cfg.get("default_dc", 50) or 50)
        dice_roll = rng.roll(dice_expr)
        roll = int(dice_roll.total)
        extra = request.extra or {}
        context: dict[str, Any] = {
            "roll": roll,
            "rolls": list(dice_roll.rolls),
            "dice_total": roll,
            "dc": dc,
            "skill": skill,
            "skill_value": skill_value,
            "attribute_value": attribute_value,
            "difficulty": request.difficulty,
            "difficulty_tier": tier,
            "tier": tier,
            "bonus": float(extra.get("bonus") or 0),
        }
        try:
            target_raw = evaluate_formula(
                str(cfg.get("target_formula") or "skill_value * difficulty_tier"),
                context,
            )
            target = int(round(float(target_raw)))
            context["target"] = target
            success = bool(
                evaluate_formula(
                    str(cfg.get("success_formula") or "roll <= target and roll <= dc"),
                    context,
                )
            )
            critical = bool(
                evaluate_formula(str(cfg.get("critical_formula") or "roll == 1"), context)
            )
            fumble = bool(
                evaluate_formula(str(cfg.get("fumble_formula") or "roll == 100"), context)
            )
        except (DeclarativeFormulaError, TypeError, ValueError) as exc:
            raise ValueError(f"声明式检定公式错误：{exc}") from exc
        context["success"] = success
        context["outcome"] = "成功" if success else "失败"
        if critical:
            degree = "critical"
        elif fumble:
            degree = "fumble"
        elif success:
            degree = "success"
        else:
            degree = "failure"
        template = str(
            cfg.get("detail_template")
            or "{skill} 检定：掷出 {roll}，目标 {target}，DC {dc}，{outcome}"
        )
        try:
            detail = template.format_map(
                {key: context.get(key, "") for key in context}
            )
        except Exception:
            detail = f"{skill} 检定：掷出 {roll}，目标 {target}，DC {dc}，{context['outcome']}"
        return CheckResult(
            success=success,
            degree=degree,
            rolls=dice_roll.rolls,
            total=roll,
            target=target,
            detail=detail,
            payload={
                "kind": request.kind,
                "skill": skill,
                "roll": roll,
                "rolls": list(dice_roll.rolls),
                "target": target,
                "dc": dc,
                "difficulty": request.difficulty,
                "tier": tier,
                "success": success,
                "degree": degree,
                "detail": detail,
                "ruleset_version": self.descriptor.version,
            },
        )

    # ---- 状态效果 ----

    def apply_effects(
        self,
        actor: dict[str, Any],
        effects: Sequence[Effect],
        ctx: Any = None,
    ) -> EffectResult:
        sheet = copy.deepcopy(actor)
        applied: list[Effect] = []
        rejected: list[dict[str, Any]] = []
        aliases = (
            self.effect_config.get("field_aliases")
            if isinstance(self.effect_config.get("field_aliases"), dict)
            else {}
        )
        per_resource = (
            self.effect_config.get("per_resource")
            if isinstance(self.effect_config.get("per_resource"), dict)
            else {}
        )
        for effect in effects:
            if effect.kind not in {"delta", "set"}:
                rejected.append({"effect": effect.kind, "reason": "不支持的效果类型"})
                continue
            field = str(aliases.get(effect.target, effect.target))
            spec = self.resource_specs.get(field)
            if spec is None:
                rejected.append({"effect": effect.target, "reason": "不支持的字段"})
                continue
            try:
                delta = int(effect.value or 0)
            except (TypeError, ValueError):
                rejected.append({"effect": field, "reason": "效果数值非法"})
                continue
            current = int(sheet.get(field, spec.get("initial", 0) or 0))
            max_field = str(spec.get("max_field") or "")
            maximum = int(
                sheet.get(max_field, spec.get("max_initial", max(current, spec.get("initial", 0))) or current)
                or current
            )
            minimum = int(spec.get("minimum", 0) or 0)
            formula_ctx = {
                "current": current,
                "delta": delta,
                "value": delta,
                "set_value": delta,
                "maximum": maximum,
                "minimum": minimum,
            }
            resource_cfg = (
                per_resource.get(field)
                if isinstance(per_resource.get(field), dict)
                else {}
            )
            try:
                if effect.kind == "delta":
                    formula = str(
                        resource_cfg.get("delta_formula")
                        or self.effect_config.get("delta_formula")
                        or "current + delta"
                    )
                else:
                    formula = str(
                        resource_cfg.get("set_formula")
                        or self.effect_config.get("set_formula")
                        or "set_value"
                    )
                raw_after = evaluate_formula(formula, formula_ctx)
                after = int(round(float(raw_after)))
            except (DeclarativeFormulaError, TypeError, ValueError) as exc:
                rejected.append(
                    {"effect": field, "reason": f"声明式效果公式错误：{exc}"}
                )
                continue
            after = max(minimum, min(maximum, after))
            sheet[field] = after
            if max_field and max_field in sheet:
                pass
            applied.append(
                Effect(
                    kind=effect.kind,
                    target=field,
                    value=after - current if effect.kind == "delta" else after,
                    meta={"before": current, "after": after},
                )
            )
        return EffectResult(
            actor=sheet, applied=tuple(applied), rejected=tuple(rejected)
        )

    # ---- 面板与工具 ----

    def build_panel(
        self,
        sheet: dict[str, Any],
        *,
        state: dict[str, Any],
        viewer: str = "player",
    ) -> PanelSpec:
        vitals = tuple(
            FieldSpec(
                id=resource_id,
                label=str(spec.get("label") or resource_id),
                kind="resource",
                value=int(sheet.get(resource_id, spec.get("initial", 0)) or 0),
                max_value=int(
                    sheet.get(
                        str(spec.get("max_field") or ""),
                        spec.get("max_initial", spec.get("initial", 0)),
                    )
                    or 0
                ),
            )
            for resource_id, spec in self.resource_specs.items()
        )
        attributes = tuple(
            FieldSpec(
                id=key,
                label=str(spec.get("label") or key),
                kind="number",
                value=int(
                    (sheet.get("attributes") or {}).get(
                        key, spec.get("default", 10)
                    )
                    or 0
                ),
            )
            for key, spec in self.attribute_specs.items()
        )
        skills = tuple(
            {
                "id": str(key),
                "label": str(key),
                "value": int(value),
                "proficient": int(value) >= 50,
            }
            for key, value in (sheet.get("skills") or {}).items()
        )
        first_label = next(
            (
                f"{spec.get('label') or rid} {sheet.get(rid, spec.get('initial', 0))}/"
                f"{sheet.get(str(spec.get('max_field') or ''), '')}"
                for rid, spec in self.resource_specs.items()
            ),
            "",
        )
        return PanelSpec(
            template="custom_d100.declarative.v1",
            title=f"{sheet.get('name', '角色')} · {first_label}".strip(" ·"),
            sections=(
                SectionSpec(id="vitals", title="状态", fields=vitals),
                SectionSpec(id="attributes", title="属性", fields=attributes),
                SectionSpec(id="skills", title="技能", kind="table", rows=skills),
                SectionSpec(
                    id="story",
                    title="故事",
                    kind="text",
                    fields=(
                        FieldSpec(
                            id="story",
                            label="背景",
                            kind="text",
                            value=sheet.get("story", ""),
                        ),
                    ),
                ),
                SectionSpec(
                    id="inventory",
                    title="背包",
                    kind="fields",
                    fields=(
                        FieldSpec(
                            id="inventory",
                            label="物品",
                            kind="list",
                            value=list(sheet.get("inventory") or []),
                        ),
                    ),
                ),
            ),
        )

    def tool_specs(self, *, pack: Any = None) -> Sequence[ToolSpec]:
        resource_ids = self.resource_order or ["hp"]
        return (
            ToolSpec(
                name="roll_dice",
                description="掷骰，表达式如 1d100、2d6+3。",
                parameters={
                    "type": "object",
                    "properties": {"expr": {"type": "string"}},
                    "additionalProperties": True,
                },
                handler_key="roll_dice",
            ),
            ToolSpec(
                name="check_skill",
                description=(
                    "声明式检定：骰子表达式、目标公式与成功条件来自规则配置。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "skill": {"type": "string"},
                        "dc": {"type": "integer"},
                        "target_key": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
            ),
            ToolSpec(
                name="move_token",
                description="在地图区域之间移动 token，并揭示目标区域。",
                parameters={
                    "type": "object",
                    "properties": {
                        "token_id": {"type": "string"},
                        "to": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="move_token",
            ),
            ToolSpec(
                name="update_character",
                description=f"修改角色资源：{', '.join(resource_ids)}。",
                parameters={
                    "type": "object",
                    "properties": {
                        "field": {"enum": resource_ids},
                        "delta": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="effect",
            ),
            ToolSpec(
                name="resolve_node",
                description="标记当前关键节点已解决并推进到下一节点或结局。",
                parameters={
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string"},
                        "outcome": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="resolve_node",
            ),
        )

    def prompt_fragment(
        self,
        *,
        module: Any = None,
        scene: dict[str, Any] | None = None,
        state: dict[str, Any] | None = None,
        mode: str = "",
    ) -> str:
        return str(
            self.config.get("prompt_fragment")
            or "当前使用自定义声明式规则：检定与状态效果由配置公式驱动；状态变化必须通过工具执行。"
        )
