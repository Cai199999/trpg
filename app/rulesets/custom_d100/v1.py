"""自定义 d100 v1：把重构前的 d100/灯塔行为封装成规则引擎。

目标：
- 现有 13 个测试与旧演示入口行为不变；
- 判定、角色校验、面板、工具清单都通过协议暴露；
- 不依赖数据库/Web/文件系统，便于单测。
"""

from __future__ import annotations

from app.domain.ruleset_profiles import capabilities_for_ruleset

from typing import Any, Sequence

from app.domain.character_labels import CUSTOM_ATTRIBUTE_LABELS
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
from app.rulesets.custom_d100.common import clone_default_character

DEFAULT_SKILL = "investigation"
DEFAULT_DC = 50
DEFAULT_SKILL_TARGET = 30

V1_DESCRIPTOR = RuleSetDescriptor(
    id="custom_d100",
    name="自定义 d100（旧版）",
    version="1.0",
    engine_key="custom_d100_v1",
    family="custom",
    character_schema_version="0.1",
    license_name="LicenseRef-Original",
    attribution="trpg-agent 原创规则与内容。",
    capabilities=capabilities_for_ruleset("custom_d100"),
)


class CustomD100V1:
    descriptor = V1_DESCRIPTOR

    # ---- 角色卡 ----

    def character_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "required": ["name", "hp", "max_hp", "sanity", "max_sanity"],
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "hp": {"type": "integer", "minimum": 0},
                "max_hp": {"type": "integer", "minimum": 1},
                "sanity": {"type": "integer", "minimum": 0},
                "max_sanity": {"type": "integer", "minimum": 1},
                "attributes": {"type": "object"},
                "skills": {"type": "object"},
                "inventory": {"type": "array"},
                "story": {"type": "string"},
            },
        }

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
        for field in ("hp", "max_hp", "sanity", "max_sanity"):
            value = sheet.get(field)
            if not isinstance(value, int) or value < 0:
                issues.append(
                    ValidationIssue(
                        "RESOURCE_INVALID", field, f"{field} 必须是非负整数"
                    )
                )
        if isinstance(sheet.get("hp"), int) and isinstance(sheet.get("max_hp"), int):
            if sheet["hp"] > sheet["max_hp"]:
                issues.append(
                    ValidationIssue("HP_OVERFLOW", "hp", "HP 不能超过最大 HP")
                )
        if isinstance(sheet.get("sanity"), int) and isinstance(
            sheet.get("max_sanity"), int
        ):
            if sheet["sanity"] > sheet["max_sanity"]:
                issues.append(
                    ValidationIssue("SANITY_OVERFLOW", "sanity", "理智不能超过最大理智")
                )
        for field in ("attributes", "skills"):
            if not isinstance(sheet.get(field, {}), dict):
                issues.append(
                    ValidationIssue("TYPE_INVALID", field, f"{field} 必须是对象")
                )
        if not isinstance(sheet.get("inventory", []), list):
            issues.append(
                ValidationIssue("TYPE_INVALID", "inventory", "inventory 必须是数组")
            )
        return ValidationReport(ok=not issues, issues=tuple(issues))

    def initial_character(
        self,
        *,
        pregen: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        pack: Any = None,
    ) -> dict[str, Any]:
        if pregen:
            return dict(pregen)
        return clone_default_character()

    def validate_run_sheet(
        self, run_sheet: dict[str, Any], *, pack: Any = None
    ) -> ValidationReport:
        issues: list[ValidationIssue] = []
        if not run_sheet.get("id"):
            issues.append(ValidationIssue("MODULE_ID_REQUIRED", "id", "模组缺少 id"))
        nodes = run_sheet.get("key_nodes", [])
        if not nodes:
            issues.append(
                ValidationIssue(
                    "NODES_REQUIRED", "key_nodes", "模组至少需要一个关键节点"
                )
            )
        node_ids = {node.get("id") for node in nodes if node.get("id")}
        for node in nodes:
            for link in node.get("links", []):
                if link.get("to") and link["to"] not in node_ids:
                    issues.append(
                        ValidationIssue(
                            "LINK_TARGET_MISSING",
                            "key_nodes",
                            f"节点 {node.get('id')} 指向不存在的节点 {link['to']}",
                            "warning",
                        )
                    )
        return ValidationReport(ok=not issues, issues=tuple(issues))

    def initial_state(
        self, run_sheet: dict[str, Any], *, party: Sequence[dict[str, Any]] = ()
    ) -> dict[str, Any]:
        nodes = run_sheet.get("key_nodes", [])
        return {
            "current_node_id": nodes[0]["id"] if nodes else None,
            "resolved_nodes": [],
            "clues": [],
            "ending": None,
            "clock_min": 0,
            "world_clock_min": 0,
            "turn_count": 0,
        }

    # ---- 判定与效果 ----

    def resolve_check(
        self, request: CheckRequest, actor: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        skill = request.target_key or DEFAULT_SKILL
        target = int(actor.get("skills", {}).get(skill, DEFAULT_SKILL_TARGET))
        dc = request.dc if request.dc is not None else DEFAULT_DC
        roll = rng.d100()
        success = roll <= target and roll <= dc
        if success:
            reason = f"掷出 {roll} ≤ 目标 {target} 且 ≤ DC {dc}"
        else:
            reasons = []
            if roll > target:
                reasons.append(f"掷出 {roll} > 目标 {target}")
            if roll > dc:
                reasons.append(f"掷出 {roll} > DC {dc}")
            reason = "；".join(reasons)
        detail = f"{skill} 检定：{reason}，{'成功' if success else '失败'}"
        if roll == 1:
            degree = "critical"
        elif roll == 100:
            degree = "fumble"
        elif success:
            degree = "success"
        else:
            degree = "failure"
        return CheckResult(
            success=success,
            degree=degree,
            rolls=(roll,),
            total=roll,
            target=target,
            detail=detail,
            payload={
                "skill": skill,
                "roll": roll,
                "target": target,
                "dc": dc,
                "success": success,
                "detail": detail,
            },
        )

    def apply_effects(
        self,
        actor: dict[str, Any],
        effects: Sequence[Effect],
        ctx: Any = None,
    ) -> EffectResult:
        sheet = dict(actor)
        applied: list[Effect] = []
        rejected: list[dict[str, Any]] = []
        for effect in effects:
            if effect.kind not in {"delta", "set"}:
                rejected.append({"effect": effect.kind, "reason": "不支持的效果类型"})
                continue
            field = effect.target
            # 叙事/道具效果常用 derived.san 作为路径，经 EffectService 归一
            # 后可能得到 san；自定义规则的角色字段是 sanity，这里做同义映射。
            if field == "san":
                field = "sanity"
            if field not in {"hp", "sanity"}:
                rejected.append({"effect": field, "reason": "不支持的字段"})
                continue
            before = int(sheet.get(field, 0))
            maximum = int(sheet.get(f"max_{field}", before))
            if effect.kind == "delta":
                after = before + int(effect.value or 0)
            else:
                after = int(effect.value or 0)
            after = max(0, min(maximum, after))
            sheet[field] = after
            applied.append(
                Effect(
                    kind=effect.kind,
                    target=field,
                    value=after - before if effect.kind == "delta" else after,
                    meta={"before": before, "after": after},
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
        vitals = (
            FieldSpec(
                id="hp",
                label="HP",
                kind="resource",
                value=int(sheet.get("hp", 0)),
                max_value=int(sheet.get("max_hp", 0)),
            ),
            FieldSpec(
                id="sanity",
                label="理智",
                kind="resource",
                value=int(sheet.get("sanity", 0)),
                max_value=int(sheet.get("max_sanity", 0)),
            ),
        )
        attributes = tuple(
            FieldSpec(
                id=str(key),
                label=f"{str(key).upper()} "
                f"{CUSTOM_ATTRIBUTE_LABELS.get(str(key), '')}",
                kind="number",
                value=int(value),
            )
            for key, value in (sheet.get("attributes") or {}).items()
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
        return PanelSpec(
            template="custom_d100.v1",
            title=f"{sheet.get('name', '调查员')} · HP "
            f"{sheet.get('hp', 0)}/{sheet.get('max_hp', 0)}",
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
                description="d100 技能检定：掷出 ≤ 技能值且 ≤ DC 为成功。",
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
                description="修改角色资源，目前支持 hp / sanity。",
                parameters={
                    "type": "object",
                    "properties": {
                        "field": {"enum": ["hp", "sanity"]},
                        "delta": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="effect",
            ),
            ToolSpec(
                name="form_conclusion",
                description=(
                    "玩家主动推理后提交结论；evidence_clue_ids 必须是已发现的线索 id。"
                    "引擎校验证据数量与独立来源，通过后解锁路径/结局；"
                    "证据不足时返回缺失信息，不直接给答案。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "conclusion_id": {"type": "string"},
                        "evidence_clue_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "reasoning": {"type": "string"},
                    },
                    "required": ["conclusion_id", "evidence_clue_ids"],
                    "additionalProperties": True,
                },
                handler_key="form_conclusion",
                brief="提交玩家推理并校验证据。",
            ),
            ToolSpec(
                name="use_item",
                description="使用背包中的道具：校验归属/可见性/次数，应用效果并扣次数。",
                parameters={
                    "type": "object",
                    "properties": {"item_id": {"type": "integer"}},
                    "required": ["item_id"],
                    "additionalProperties": True,
                },
                handler_key="use_item",
                brief="使用个人或公共道具；扣次数并应用效果。",
            ),
            ToolSpec(
                name="share_item",
                description=(
                    "把当前玩家的个人道具公开到公共背包；同一件道具只改"
                    "个人/公共标签，不复制。"
                ),
                parameters={
                    "type": "object",
                    "properties": {"item_id": {"type": "integer"}},
                    "required": ["item_id"],
                    "additionalProperties": True,
                },
                handler_key="share_item",
                brief="公开个人道具：个人→公共，只改标签。",
            ),
            ToolSpec(
                name="resolve_node",
                description=(
                    "标记关键节点已解决，并按链接推进或结束本局。"
                    "可选携带 dynamic_node/dynamic_ending 提议运行期新场景或兜底结局。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string"},
                        "outcome": {"type": "string"},
                    
                        "dynamic_node": {
                            "type": "object",
                            "description": (
                                "可选：玩家明确转入剧本外的新场景/支线、且当前节点仍有既有后续路径时，"
                                "LLM 可提议一个中间场景；只填 title/summary/guidance，"
                                "不得新增线索、物品或已确认事实；服务端会限次、校验并记录。"
                            ),
                            "properties": {
                                "title": {"type": "string"},
                                "summary": {"type": "string"},
                                "guidance": {"type": "string"},
                            },
                            "additionalProperties": True,
                        },
                        "dynamic_ending": {
                            "type": "object",
                            "description": (
                                "可选：仅当 world.current_node.ending_choices 为空且无预设结局可套用时，"
                                "提议一个收束结局；服务端只在没有既有结局匹配时采用并记录为 generated。"
                            ),
                            "properties": {
                                "title": {"type": "string"},
                                "summary": {"type": "string"},
                                "epilogue": {"type": "string"},
                                "theme_axis": {"type": "string"},
                                "value_tradeoff": {"type": "string"},
                            },
                            "additionalProperties": True,
                        },
},
                    "additionalProperties": True,
                },
                handler_key="resolve_node",
            ),
            ToolSpec(
                name="propose_story_chain",
                description=(
                    "主持 Agent 判定玩家交互触发故事链路事件时使用：请求异步生成一条新的故事链路"
                    "（同一故事世界与状态，不分段直接生成；继承玩法模式与角色信息可见性）。"
                    "只传 action 新方向、reason 触发理由与 evidence 玩家行动/状态证据；"
                    "系统立即返回 queued 并在后台生成，成功/失败通过事件与链状态广播；"
                    "临时侧场景继续用 dynamic_node，不要用本工具。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "description": "新故事链路方向（玩家可见描述，不超过 200 字）",
                        },
                        "reason": {
                            "type": "string",
                            "description": "主持判定触发的理由（例如玩家明确转向新目标）",
                        },
                        "evidence": {
                            "type": "string",
                            "description": "触发证据：玩家原话/刚发生的事件或状态变化",
                        },
                    },
                    "required": ["action"],
                    "additionalProperties": True,
                },
                handler_key="propose_story_chain",
            ),

            ToolSpec(
                name="ask_player",
                description=(
                    "当不确定玩家意图、或需要玩家做一个明确决定时，"
                    "向当前玩家提出一个简短问题与若干选项；"
                    "回答会作为隐藏事件记录，供后续叙事使用。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {"type": "string"},
                        "options": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": ["question"],
                    "additionalProperties": True,
                },
                handler_key="ask_player",
            ),
            ToolSpec(
                name="send_gm_message",
                description=(
                    "向当前玩家发送一条仅该玩家与 GM 可见的密语；"
                    "涉及暗线、私人线索、秘密约定时必须使用，不得写进公开叙事。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "secret": {"type": "boolean"},
                    },
                    "required": ["text"],
                    "additionalProperties": True,
                },
                handler_key="send_gm_message",
            ),
            ToolSpec(
                name="open_secret_thread",
                description=(
                    "遇到与当前玩家暗线相关的事件时，静默开启一个暗线线程；"
                    "暗线 Agent 会在该玩家的 GM 频道与其多轮沟通。"
                    "本工具立即返回，不阻塞公开回合。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string"},
                        "public_summary": {"type": "string"},
                        "options": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "suggested": {"type": "string"},
                        "deadline_node_id": {"type": "string"},
                    },
                    "required": ["reason"],
                    "additionalProperties": True,
                },
                handler_key="open_secret_thread",
            ),
            ToolSpec(
                name="send_gm_note",
                description=(
                    "向真人房主 GM 发送一条仅 GM 可见的辅助提示；"
                    "AI 作为真人 GM 助手时使用。"
                ),
                parameters={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": True,
                },
                handler_key="send_gm_note",
            ),
        )

    def apply_failure_resource_effects(
        self, sheet: dict[str, Any], effects: dict[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        import copy

        updated = copy.deepcopy(sheet)
        applied: list[dict[str, Any]] = []
        for field, delta in effects.items():
            if field not in {"hp", "sanity"}:
                continue
            try:
                delta = int(delta)
            except (TypeError, ValueError):
                continue
            before = updated.get(field, 0)
            maximum = updated.get(f"max_{field}", before)
            after = max(0, min(int(maximum), int(before) + delta))
            updated[field] = after
            applied.append({"field": field, "before": int(before), "after": after})
        return updated, applied

    def narration_validation_spec(self):
        from app.domain.rulesets.narration_spec import CUSTOM_NARRATION_SPEC

        return CUSTOM_NARRATION_SPEC

    def resolve_planned_check(
        self,
        tool: str,
        sheet: dict[str, Any],
        args: dict[str, Any],
        action: str = "",
    ) -> dict[str, Any] | None:
        if tool != "check_skill":
            return None
        from app.domain.rulesets.spi import score_custom_check_candidate

        return {
            "args": dict(args),
            "score": score_custom_check_candidate(sheet, dict(args)),
            "bucket": "public",
        }

    def prompt_fragment(
        self,
        *,
        module: Any = None,
        scene: dict[str, Any] | None = None,
        state: dict[str, Any] | None = None,
        mode: str = "",
    ) -> str:
        return (
            "当前使用自定义 d100 规则：检定掷 1d100，掷出 ≤ 技能值且 ≤ DC 为成功。\n"
            "角色资源为 HP 与理智；任何状态变化必须通过工具执行，不要自行修改数值。\n"
            "关键节点由工具推进，叙事不能绕过节点状态。"
        )
