"""CoC 7e 核心规则引擎（非官方兼容）。

范围：属性/派生值、技能检定、奖励/惩罚骰、理智、对抗、最小战斗。
不包含官方规则书原文、表格、角色卡排版或官方模组。
"""

from __future__ import annotations

from app.domain.ruleset_profiles import capabilities_for_ruleset

import copy
from typing import Any, Sequence

from app.domain.character_labels import GENDER_OPTIONS
from app.rulesets.coc7e.character_rules import COC_CHARACTERISTIC_LABELS
from app.domain.coc_skills import COC_SKILL_LABELS, skill_base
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
from app.domain.traits import scope_label
from app.rulesets.coc7e.checks import (
    degree_label,
    is_success,
    luck_spend_quote,
    opposed_result,
    pushable_check,
    roll_d100,
    success_level,
)

CHARACTERISTIC_KEYS = ("str", "con", "siz", "dex", "app", "int", "pow", "edu")

# 角色面板只负责展示文案，不参与规则裁决。
HOOK_FIELD_LABELS = {
    "key_connections": "关键连接",
    "important_person": "重要之人",
    "meaningful_place": "意义深长之地",
    "precious_item": "珍贵之物",
}
HOOK_STATUS_LABELS = {
    "active": "已触发",
    "escalated": "已升级",
    "rescued": "已救出",
    "protected": "已保护",
    "abandoned": "已放弃",
    "investigated": "已调查",
}

DEFAULT_COC_CHARACTER: dict[str, Any] = {
    "name": "艾琳·布莱克",
    "occupation": "地方记者",
    "age": 29,
    "characteristics": {
        "str": 50,
        "con": 55,
        "siz": 60,
        "dex": 55,
        "app": 50,
        "int": 65,
        "pow": 60,
        "edu": 70,
    },
    "luck": 55,
    "skills": {
        "spot_hidden": 55,
        "listen": 50,
        "library_use": 60,
        "psychology": 45,
        "fighting_brawl": 40,
        "dodge": 27,
        "firearms_handgun": 35,
        "occult": 15,
    },
    "combat": {
        "weapons": [
            {
                "id": "revolver",
                "name": "左轮手枪",
                "skill": "firearms_handgun",
                "damage": "1d10",
            }
        ],
        "armor": 0,
        "conditions": [],
        "dying": False,
        "unconscious": False,
    },
    "mythos": {"cthulhu_mythos": 0, "sanity_effects": []},
    "inventory": ["笔记本", "手电", "左轮手枪"],
    "key_connections": "",
    "important_person": "",
    "meaningful_place": "",
    "precious_item": "",
    "background": {
        "personal_description": "瘦削、警觉，习惯把听到的每句话都记下来。",
        "ideology": "真相必须被记录下来。",
    },
}

COC_DESCRIPTOR = RuleSetDescriptor(
    id="coc7e",
    name="CoC 7e 核心（非官方兼容）",
    version="1.0",
    engine_key="coc7e_v1",
    family="coc",
    character_schema_version="1.0",
    license_name="LicenseRef-Original",
    attribution="只实现机制与原创表述，不含 Chaosium 官方规则书文本。",
    capabilities=capabilities_for_ruleset("coc7e"),
)


def derive_values(
    characteristics: dict[str, int],
    *,
    luck: int | None = None,
    mythos: int = 0,
) -> dict[str, Any]:
    con = int(characteristics.get("con", 50))
    siz = int(characteristics.get("siz", 50))
    pow_ = int(characteristics.get("pow", 50))
    dex = int(characteristics.get("dex", 50))
    str_ = int(characteristics.get("str", 50))

    hp_max = max(1, (con + siz) // 10)
    mp_max = max(1, pow_ // 5)
    san_max = max(0, min(99, 99 - int(mythos)))
    san = min(pow_, san_max)
    if dex < siz and str_ < siz:
        mov = 7
    elif dex > siz and str_ > siz:
        mov = 9
    else:
        mov = 8

    total = str_ + siz
    if total <= 64:
        damage_bonus, build = "0", 0
    elif total <= 84:
        damage_bonus, build = "1d4", 1
    elif total <= 124:
        damage_bonus, build = "1d6", 2
    else:
        # 高端体格简化处理；入门模组不使用。
        damage_bonus, build = "2d6", 3

    return {
        "hp": hp_max,
        "max_hp": hp_max,
        "mp": mp_max,
        "max_mp": mp_max,
        "san": san,
        "max_san": san_max,
        "mov": mov,
        "dodge": dex // 2,
        "damage_bonus": damage_bonus,
        "build": build,
        "major_wound_threshold": max(1, hp_max // 2),
    }


def normalize_character(sheet: dict[str, Any]) -> dict[str, Any]:
    character = copy.deepcopy(sheet)
    characteristics = {
        key: int(character.get("characteristics", {}).get(key, 50))
        for key in CHARACTERISTIC_KEYS
    }
    character["characteristics"] = characteristics
    mythos = int(character.get("mythos", {}).get("cthulhu_mythos", 0))
    computed = derive_values(characteristics, luck=character.get("luck"), mythos=mythos)
    derived = dict(character.get("derived") or {})
    for key, value in computed.items():
        if key in {"hp", "mp", "san"}:
            derived.setdefault(key, value)
        else:
            derived[key] = value
    # 当前值不能超过上限。
    derived["hp"] = max(
        0, min(int(derived.get("hp", computed["hp"])), computed["max_hp"])
    )
    derived["mp"] = max(
        0, min(int(derived.get("mp", computed["mp"])), computed["max_mp"])
    )
    derived["san"] = max(
        0, min(int(derived.get("san", computed["san"])), computed["max_san"])
    )
    character["derived"] = derived
    character.setdefault("skills", {})
    character.setdefault("combat", {"weapons": [], "armor": 0, "conditions": []})
    character.setdefault("inventory", [])
    character.setdefault("background", {})
    for key in (
        "key_connections",
        "important_person",
        "meaningful_place",
        "precious_item",
    ):
        character.setdefault(key, "")
    character.setdefault("mythos", {"cthulhu_mythos": mythos})
    # conditions 归一到顶层；旧数据可能只写在 combat.conditions。
    top_conditions = list(character.get("conditions") or [])
    combat_conditions = list((character.get("combat") or {}).get("conditions") or [])
    merged_conditions = list(dict.fromkeys(top_conditions + combat_conditions))
    character["conditions"] = merged_conditions
    if isinstance(character.get("combat"), dict):
        character["combat"]["conditions"] = merged_conditions
    character.setdefault("traits", [])
    character["removed_skills"] = [
        str(item)
        for item in (character.get("removed_skills") or [])
        if str(item).strip()
    ]
    return character


def _trait_panel_item(trait: dict[str, Any]) -> dict[str, Any]:
    """把权威 trait 记录转成面板展示项；前端只按 scope_type 上色。"""
    scope = str(trait.get("scope") or "")
    if scope == "permanent":
        scope_type = "permanent"
        remaining = None
    elif scope.startswith("adventures:"):
        scope_type = "adventures"
        try:
            remaining = int(scope.split(":", 1)[1])
        except (TypeError, ValueError):
            remaining = 1
    else:
        scope_type = "event"
        remaining = None
    visibility = str(trait.get("visibility") or "owner")
    source = str(trait.get("source_type") or "")
    source_id = str(trait.get("source_id") or "")
    return {
        "trait_id": trait.get("trait_id"),
        "name": trait.get("name") or trait.get("trait_id"),
        "scope": scope,
        "scope_label": scope_label(scope),
        "scope_type": scope_type,
        "remaining": remaining,
        "stacks": int(trait.get("stacks") or 1),
        "source": f"{source}:{source_id}" if source_id else source,
        "removable": scope_type != "permanent",
        "visibility": visibility,
        "visibility_label": {
            "owner": "本人",
            "table": "队伍",
            "dm": "DM",
        }.get(visibility, visibility),
    }


class CoC7eRuleSet:
    descriptor = COC_DESCRIPTOR

    # ---- 角色卡 ----

    def character_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "required": ["name", "characteristics", "skills"],
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "occupation": {"type": "string"},
                "age": {"type": "integer", "minimum": 1},
                "characteristics": {
                    "type": "object",
                    "required": list(CHARACTERISTIC_KEYS),
                    "additionalProperties": {"type": "integer", "minimum": 1},
                },
                "luck": {"type": "integer", "minimum": 0},
                "skills": {"type": "object"},
                "derived": {"type": "object"},
                "combat": {"type": "object"},
                "mythos": {"type": "object"},
                "inventory": {"type": "array"},
                # 背景钩子：用于把角色私人关系写进剧情，不作为硬性必填。
                "key_connections": {"type": "string"},
                "important_person": {"type": "string"},
                "meaningful_place": {"type": "string"},
                "precious_item": {"type": "string"},
                "background": {"type": "object"},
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
        normalized = normalize_character(sheet)
        if not str(normalized.get("name", "")).strip():
            issues.append(ValidationIssue("NAME_REQUIRED", "name", "角色名不能为空"))
        for key in CHARACTERISTIC_KEYS:
            value = normalized["characteristics"].get(key)
            if not isinstance(value, int) or not 1 <= value <= 99:
                issues.append(
                    ValidationIssue(
                        "CHARACTERISTIC_INVALID", key, f"属性 {key} 必须在 1-99"
                    )
                )
        for skill, value in (normalized.get("skills") or {}).items():
            if not isinstance(value, int) or not 0 <= value <= 99:
                issues.append(
                    ValidationIssue(
                        "SKILL_INVALID", f"skills.{skill}", "技能值必须在 0-99"
                    )
                )
        derived = normalized.get("derived", {})
        if derived.get("hp", 0) > derived.get("max_hp", 0):
            issues.append(ValidationIssue("HP_OVERFLOW", "derived.hp", "HP 超上限"))
        if derived.get("san", 0) > derived.get("max_san", 0):
            issues.append(
                ValidationIssue("SANITY_OVERFLOW", "derived.san", "理智超上限")
            )
        return ValidationReport(
            ok=not issues, issues=tuple(issues), normalized=normalized
        )

    def initial_character(
        self,
        *,
        pregen: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        pack: Any = None,
    ) -> dict[str, Any]:
        if pregen:
            return normalize_character(pregen)
        return normalize_character(DEFAULT_COC_CHARACTER)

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
        if not run_sheet.get("scene"):
            issues.append(ValidationIssue("SCENE_REQUIRED", "scene", "模组缺少场景"))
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
            "turn_count": 0,
        }

    # ---- 判定 ----

    def resolve_check(
        self, request: CheckRequest, actor: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        character = normalize_character(actor)
        if request.kind == "sanity":
            return self._sanity_check(request, character, rng)
        if request.kind == "opposed":
            return self._opposed_check(request, character, rng)
        if request.kind == "attack":
            return self._attack_check(request, character, rng)
        return self._skill_check(request, character, rng)

    def _skill_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        label = request.target_key or "spot_hidden"
        if request.kind == "characteristic":
            base = int(character["characteristics"].get(label, 50))
        else:
            base = skill_base(character, label)
        target = self._difficulty_target(base, request.difficulty)
        roll, candidates = roll_d100(rng, request.bonus_dice, request.penalty_dice)
        degree = success_level(roll, target)
        success = is_success(degree)
        detail = (
            f"{label} 检定（{request.difficulty}）：掷出 {roll}，目标 {target}，"
            f"{degree_label(degree)}"
        )
        luck_spend = luck_spend_quote(
            kind=request.kind,
            roll=roll,
            target=target,
            degree=degree,
            luck_available=int(character.get("luck") or 0),
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=(roll,),
            total=roll,
            target=target,
            detail=detail,
            payload={
                "kind": request.kind,
                "skill": label,
                "roll": roll,
                "candidates": list(candidates),
                "target": target,
                "difficulty": request.difficulty,
                "bonus_dice": request.bonus_dice,
                "penalty_dice": request.penalty_dice,
                "degree": degree,
                "success": success,
                "detail": detail,
                "luck_spend": luck_spend,
                "pushable": pushable_check(
                    kind=request.kind,
                    degree=degree,
                ),
            },
        )

    def _sanity_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        target = int(character["derived"].get("san", 0))
        roll, candidates = roll_d100(rng, request.bonus_dice, request.penalty_dice)
        degree = success_level(roll, target)
        success = is_success(degree)
        loss = int(request.extra.get("success_loss" if success else "failure_loss", 0))
        effects = (Effect(kind="delta", target="san", value=-loss),) if loss else ()
        detail = (
            f"理智检定：掷出 {roll}，目标 {target}，{degree_label(degree)}，"
            f"损失 {loss} 点理智"
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=(roll,),
            total=roll,
            target=target,
            detail=detail,
            effects=effects,
            payload={
                "kind": "sanity",
                "roll": roll,
                "candidates": list(candidates),
                "target": target,
                "degree": degree,
                "success": success,
                "loss": loss,
                "temporary_insanity": loss >= 5,
                "detail": detail,
            },
        )

    def _opposed_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        label = request.target_key or "fighting_brawl"
        target = self._difficulty_target(
            skill_base(character, label), request.difficulty
        )
        opponent_target = int(request.extra.get("opponent_target", 50))
        actor_roll, _ = roll_d100(rng, request.bonus_dice, request.penalty_dice)
        opponent_roll, _ = roll_d100(rng)
        actor_degree = success_level(actor_roll, target)
        opponent_degree = success_level(opponent_roll, opponent_target)
        winner = opposed_result(
            actor_degree, actor_roll, opponent_degree, opponent_roll
        )
        detail = (
            f"对抗检定（{label}）：你 {actor_roll}/{degree_label(actor_degree)}，"
            f"对手 {opponent_roll}/{degree_label(opponent_degree)}，"
            f"{'你获胜' if winner == 'actor' else '对手获胜' if winner == 'opponent' else '平局'}"
        )
        return CheckResult(
            success=winner == "actor",
            degree=actor_degree,
            rolls=(actor_roll, opponent_roll),
            total=actor_roll,
            target=target,
            detail=detail,
            payload={
                "kind": "opposed",
                "skill": label,
                "roll": actor_roll,
                "target": target,
                "opponent_roll": opponent_roll,
                "opponent_target": opponent_target,
                "degree": actor_degree,
                "opponent_degree": opponent_degree,
                "winner": winner,
                "detail": detail,
            },
        )

    def _attack_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        label = request.target_key or "fighting_brawl"
        target = skill_base(character, label)
        roll, _ = roll_d100(rng, request.bonus_dice, request.penalty_dice)
        degree = success_level(roll, target)
        success = is_success(degree)
        damage = 0
        damage_expr = str(request.extra.get("damage", "1d6"))
        if success:
            damage_roll = rng.roll(damage_expr)
            bonus = str(character["derived"].get("damage_bonus", "0"))
            bonus_total = rng.roll(bonus).total if bonus not in {"", "0"} else 0
            damage = damage_roll.total + bonus_total
        detail = (
            f"攻击检定（{label}）：掷出 {roll}，目标 {target}，"
            f"{'命中' if success else '未命中'}"
            + (f"，伤害 {damage}" if success else "")
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=(roll,),
            total=roll,
            target=target,
            detail=detail,
            payload={
                "kind": "attack",
                "skill": label,
                "roll": roll,
                "target": target,
                "degree": degree,
                "success": success,
                "damage": damage,
                "detail": detail,
            },
        )

    def _difficulty_target(self, base: int, difficulty: str) -> int:
        if difficulty == "hard":
            return base // 2
        if difficulty == "extreme":
            return base // 5
        return base

    # ---- 效果 ----

    def apply_effects(
        self,
        actor: dict[str, Any],
        effects: Sequence[Effect],
        ctx: Any = None,
    ) -> EffectResult:
        character = normalize_character(actor)
        derived = character["derived"]
        limits = {
            "hp": "max_hp",
            "mp": "max_mp",
            "san": "max_san",
        }
        applied: list[Effect] = []
        rejected: list[dict[str, Any]] = []
        for effect in effects:
            field = effect.target
            if effect.kind not in {"delta", "set"}:
                rejected.append({"effect": effect.kind, "reason": "不支持的效果类型"})
                continue
            if field in limits:
                before = int(derived.get(field, 0))
                maximum = int(derived.get(limits[field], before))
                value = int(effect.value or 0)
                after = before + value if effect.kind == "delta" else value
                after = max(0, min(maximum, after))
                derived[field] = after
            elif field == "luck":
                before = int(character.get("luck", 0))
                value = int(effect.value or 0)
                after = before + value if effect.kind == "delta" else value
                after = max(0, min(99, after))
                character["luck"] = after
            else:
                rejected.append({"effect": field, "reason": "不支持的字段"})
                continue
            applied.append(
                Effect(
                    kind=effect.kind,
                    target=field,
                    value=after - before if effect.kind == "delta" else after,
                    meta={"before": before, "after": after},
                )
            )
        return EffectResult(
            actor=character, applied=tuple(applied), rejected=tuple(rejected)
        )

    # ---- 面板与工具 ----

    def build_panel(
        self,
        sheet: dict[str, Any],
        *,
        state: dict[str, Any],
        viewer: str = "player",
    ) -> PanelSpec:
        character = normalize_character(sheet)
        derived = character["derived"]
        vitals = (
            FieldSpec(
                id="hp",
                label="HP",
                kind="resource",
                value=int(derived.get("hp", 0)),
                max_value=int(derived.get("max_hp", 0)),
            ),
            FieldSpec(
                id="mp",
                label="MP",
                kind="resource",
                value=int(derived.get("mp", 0)),
                max_value=int(derived.get("max_mp", 0)),
            ),
            FieldSpec(
                id="san",
                label="SAN",
                kind="resource",
                value=int(derived.get("san", 0)),
                max_value=int(derived.get("max_san", 0)),
            ),
            FieldSpec(
                id="luck",
                label="幸运",
                kind="number",
                value=int(character.get("luck", 0)),
            ),
        )
        characteristics = tuple(
            FieldSpec(
                id=key,
                label=f"{key.upper()} {COC_CHARACTERISTIC_LABELS.get(key, '')}",
                kind="number",
                value=int(value),
            )
            for key, value in character["characteristics"].items()
        )
        skill_labels = dict(COC_SKILL_LABELS)
        skill_labels.update(
            {
                str(key): str(value)
                for key, value in (character.get("skill_labels") or {}).items()
                if str(value).strip()
            }
        )
        skills = tuple(
            {
                "id": key,
                "label": skill_labels.get(key, key),
                "value": int(value),
                "proficient": int(value) >= 50,
            }
            for key, value in (character.get("skills") or {}).items()
        )
        weapons = [
            weapon.get("name", weapon.get("id", ""))
            for weapon in (character.get("combat") or {}).get("weapons", [])
        ]
        hook_fields = tuple(
            FieldSpec(
                id=key,
                label=label,
                kind="text",
                value=str(character.get(key) or ""),
            )
            for key, label in (
                ("key_connections", "关键连接"),
                ("important_person", "重要之人"),
                ("meaningful_place", "意义深长之地"),
                ("precious_item", "珍贵之物"),
            )
            if str(character.get(key) or "").strip()
        )
        hook_sections = (
            (
                SectionSpec(
                    id="character_hooks",
                    title="背景钩子",
                    fields=hook_fields,
                ),
            )
            if hook_fields
            else ()
        )
        hook_meta = state.get("hook_meta") or {}
        hook_status = state.get("hook_status") or {}
        hook_status_fields = tuple(
            FieldSpec(
                id=str(event_id),
                label=HOOK_FIELD_LABELS.get(
                    str((meta or {}).get("field") or ""),
                    str((meta or {}).get("field") or "钩子"),
                ),
                kind="text",
                value=(
                    f"{(meta or {}).get('value') or ''} · "
                    f"{HOOK_STATUS_LABELS.get(str(status), str(status))}"
                ),
            )
            for event_id, meta in hook_meta.items()
            for status in (hook_status.get(event_id),)
            if status and isinstance(meta, dict)
        )
        hook_status_sections = (
            (
                SectionSpec(
                    id="character_hook_status",
                    title="钩子状态",
                    fields=hook_status_fields,
                ),
            )
            if hook_status_fields
            else ()
        )
        return PanelSpec(
            template="coc7e.v1",
            title=f"{character.get('name', '调查员')} · HP "
            f"{derived.get('hp', 0)}/{derived.get('max_hp', 0)} · SAN "
            f"{derived.get('san', 0)}/{derived.get('max_san', 0)}",
            sections=(
                SectionSpec(id="vitals", title="状态", fields=vitals),
                SectionSpec(
                    id="conditions",
                    title="当前状态",
                    fields=(
                        FieldSpec(
                            id="conditions",
                            label="状态",
                            kind="tags",
                            value=list(character.get("conditions") or []),
                        ),
                    ),
                ),
                *hook_sections,
                *hook_status_sections,
                SectionSpec(
                    id="traits",
                    title="特质",
                    fields=(
                        FieldSpec(
                            id="traits",
                            label="特质",
                            kind="traits",
                            value=[
                                _trait_panel_item(trait)
                                for trait in (character.get("traits") or [])
                                if isinstance(trait, dict)
                            ],
                        ),
                    ),
                ),
                SectionSpec(id="characteristics", title="属性", fields=characteristics),
                SectionSpec(id="skills", title="技能", kind="table", rows=skills),
                SectionSpec(
                    id="combat",
                    title="战斗",
                    fields=(
                        FieldSpec(
                            id="weapons", label="武器", kind="tags", value=weapons
                        ),
                        FieldSpec(
                            id="armor",
                            label="护甲",
                            kind="number",
                            value=int((character.get("combat") or {}).get("armor", 0)),
                        ),
                    ),
                ),
                SectionSpec(
                    id="background",
                    title="背景",
                    kind="text",
                    fields=(
                        FieldSpec(
                            id="occupation",
                            label="职业",
                            kind="text",
                            value=character.get("occupation", ""),
                        ),
                        FieldSpec(
                            id="gender",
                            label=(
                                "性别"
                                if character.get("_pregen_id")
                                else "性别（可选）"
                            ),
                            kind=(
                                "row" if character.get("_pregen_id") else "select"
                            ),
                            value=character.get("gender", ""),
                            options=(
                                () if character.get("_pregen_id") else GENDER_OPTIONS
                            ),
                        ),
                        FieldSpec(
                            id="description",
                            label="描述",
                            kind="text",
                            value=(character.get("background") or {}).get(
                                "personal_description", ""
                            ),
                        ),
                    ),
                ),
            ),
        )

    def tool_specs(self, *, pack: Any = None) -> Sequence[ToolSpec]:
        difficulty = {"enum": ["regular", "hard", "extreme"]}
        return (
            ToolSpec(
                name="roll_dice",
                description="掷骰，表达式如 1d100、1d10+2。",
                parameters={
                    "type": "object",
                    "properties": {"expr": {"type": "string"}},
                    "additionalProperties": True,
                },
                handler_key="roll_dice",
                brief="掷骰，如 1d100、1d10+2。",
            ),
            ToolSpec(
                name="coc_check",
                description=(
                    "CoC 技能/属性检定：d100 掷出 ≤ 目标为成功。"
                    "目标由你选择的技能/属性与难度计算，骰子结果不会改变目标。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"enum": ["skill", "characteristic"]},
                        "skill": {"type": "string"},
                        "actor": {
                            "type": "string",
                            "description": (
                                "可选：执行检定的角色名或 member_id；"
                                "缺省为当前行动者。队伍里任何真人/AI 角色都可以。"
                            ),
                        },
                        "intent": {
                            "type": "string",
                            "description": (
                                "可选：CoC 检定意图 id（如 climb / fight）；"
                                "不确定可留空，服务端会按行动文本兜底。"
                                "不要填高层类别标签（skill/combat）或行动原句。"
                            ),
                        },
                        "difficulty": difficulty,
                        "bonus_dice": {"type": "integer"},
                        "penalty_dice": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
                brief="技能/属性检定；d100 ≤ 目标成功。",
            ),
            ToolSpec(
                name="coc_hidden_check",
                description=(
                    "暗骰：守秘人静默进行技能/属性检定，掷出值与结果只进入 GM 上下文，"
                    "玩家看不到骰子或数值。用于被动察觉、隐藏对抗、NPC 暗中行动、"
                    "玩家不该知道自己正在被检定的场合。叙事只呈现可感知的后果。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"enum": ["skill", "characteristic"]},
                        "skill": {"type": "string"},
                        "actor": {
                            "type": "string",
                            "description": (
                                "可选：执行检定的角色名或 member_id；"
                                "缺省为当前行动者。队伍里任何真人/AI 角色都可以。"
                            ),
                        },
                        "intent": {
                            "type": "string",
                            "description": (
                                "可选：CoC 检定意图 id（如 climb / fight）；"
                                "不确定可留空，服务端会按行动文本兜底。"
                            ),
                        },
                        "difficulty": difficulty,
                        "bonus_dice": {"type": "integer"},
                        "penalty_dice": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_hidden_check",
                brief="暗骰检定；结果仅 GM 可见。",
            ),
            ToolSpec(
                name="coc_spend_luck",
                description=(
                    "花幸运：玩家明确要求把刚才失败的技能/属性检定改成功时调用。"
                    "按掷出值与目标值差值扣幸运；大失败、理智/对抗/攻击检定不可用，"
                    "每次检定只能使用一次。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "skill": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_spend_luck",
                brief="花幸运把失败检定改为常规成功并扣幸运。",
            ),
            ToolSpec(
                name="coc_push_check",
                description=(
                    "推骰/孤注一掷：玩家明确要求用新方法重试刚才失败的技能检定时调用。"
                    "必须提供与上次不同的新方法 approach；重掷同一技能与难度。"
                    "失败时 KP 必须给出更严重的后果，每次检定只能推一次。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "skill": {"type": "string"},
                        "approach": {
                            "type": "string",
                            "minLength": 1,
                            "description": "玩家采用的新调查方法或行动方式。",
                        },
                    },
                    "required": ["approach"],
                    "additionalProperties": True,
                },
                handler_key="coc_push_check",
                brief="推骰重掷失败技能；失败需更重后果，仅一次。",
            ),
            ToolSpec(
                name="coc_sanity_check",
                description="理智检定；按成功/失败损失 SAN，单次 ≥5 触发临时疯狂。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "sanity"},
                        "success_loss": {"type": "integer"},
                        "failure_loss": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
                brief="理智检定；按结果扣 SAN，单次 ≥5 临时疯狂。",
            ),
            ToolSpec(
                name="coc_opposed",
                description="对抗检定：比较成功等级，同级比较掷出值。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "opposed"},
                        "skill": {"type": "string"},
                        "intent": {"type": "string"},
                        "opponent_target": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
                brief="对抗检定；比较成功等级。",
            ),
            ToolSpec(
                name="coc_combat_start",
                description=(
                    "开始简化回合制战斗：按 DEX/先攻降序排列队伍与敌人，建立轮次、"
                    "当前行动者与敌人 HP。玩家明确开始战斗或攻击敌对目标时先调用本工具，"
                    "再用 coc_attack 或 coc_combat_end_turn 行动；敌方回合由引擎自动结算。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "enemies": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {
                                    "id": {"type": "string"},
                                    "name": {"type": "string"},
                                    "hp": {"type": "integer", "minimum": 1},
                                    "dex": {
                                        "type": "integer",
                                        "minimum": 0,
                                        "maximum": 100,
                                    },
                                    "attack_skill": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "maximum": 100,
                                    },
                                    "dodge": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "maximum": 100,
                                    },
                                    "damage": {"type": "string"},
                                    "skill": {"type": "string"},
                                },
                                "additionalProperties": True,
                            },
                        },
                        "reason": {"type": "string"},
                    },
                    "required": ["enemies"],
                    "additionalProperties": True,
                },
                handler_key="coc_combat_start",
                brief="开始简化回合制战斗，按先攻排序并建立轮次。",
            ),
            ToolSpec(
                name="coc_attack",
                description=(
                    "攻击检定；未开始战斗时做单次攻击检定。战斗进行中必须指定 target"
                    "（敌方 id 或名称），且只能由当前行动者行动；攻击对目标闪避做对抗检定，"
                    "命中后才造成伤害，随后推进回合并自动结算敌方回合。可用 weapon 指定"
                    "角色卡武器，或用 skill/damage 指定技能与伤害。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "attack"},
                        "actor": {"type": "string"},
                        "target": {"type": "string"},
                        "weapon": {"type": "string"},
                        "skill": {"type": "string"},
                        "damage": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_attack",
                brief="攻击检定；战斗中对抗目标闪避，命中后掷伤害并推进回合。",
            ),
            ToolSpec(
                name="coc_combat_end_turn",
                description=(
                    "结束当前玩家的战斗回合（闪避、观察、使用道具、交谈、准备撤退等"
                    "非攻击行动）。defend=true 表示进入防御姿态，下一次被攻击时闪避"
                    "获得 1 个奖励骰；随后自动推进到下一名角色并结算敌方回合。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "defend": {"type": "boolean"},
                        "description": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_combat_end_turn",
                brief="结束当前战斗回合，可声明防御姿态。",
            ),
            ToolSpec(
                name="coc_combat_end",
                description=(
                    "结束当前简化战斗（玩家逃脱、敌人投降或场景转换时使用）。"
                    "outcome 可为 fled 或 resolved。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "outcome": {"enum": ["fled", "resolved"]},
                        "reason": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_combat_end",
                brief="结束当前战斗（逃脱/收场）。",
            ),
            ToolSpec(
                name="coc_damage",
                description="对角色造成伤害，例如 delta=-3 扣除 3 HP。",
                parameters={
                    "type": "object",
                    "properties": {
                        "field": {"enum": ["hp", "mp", "san", "luck"]},
                        "delta": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="effect",
                brief="增减 HP/MP/SAN/幸运；delta 为增量。",
            ),
            ToolSpec(
                name="coc_first_aid",
                description=(
                    "急救：每次受伤后只能尝试一次。非濒死目标回复 1 HP；"
                    "濒死目标进行急救检定，成功则稳定并移除濒死。"
                    "战斗进行中仅当前行动者可以对自身或队友使用。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "target": {"type": "string"},
                        "delta": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_first_aid",
                brief="急救回复 1 HP 或稳定濒死；每次受伤只能一次。",
            ),
            ToolSpec(
                name="coc_death_save",
                description=(
                    "濒死角色的 CON 死亡豁免；成功稳定（移除濒死并标记稳定），"
                    "失败死亡。仅在角色带有“濒死”状态时使用。"
                ),
                parameters={
                    "type": "object",
                    "properties": {"difficulty": {"type": "string"}},
                    "additionalProperties": True,
                },
                handler_key="coc_death_save",
                brief="濒死 CON 豁免，决定稳定或死亡。",
            ),
            ToolSpec(
                name="coc_mythos_gain",
                description=(
                    "获得神话知识；神话值每增加 1，SAN 上限下降 1。"
                    "阅读禁忌文本、目睹神话存在或完成仪式时使用。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "amount": {"type": "integer"},
                        "source": {"type": "string"},
                    },
                    "required": ["amount"],
                    "additionalProperties": True,
                },
                handler_key="coc_mythos_gain",
                brief="获得神话知识并降低 SAN 上限。",
            ),
            ToolSpec(
                name="coc_psychoanalysis",
                description=(
                    "精神分析治疗：角色有长期疯狂或需要恢复 SAN 时，对自身或队友进行一次"
                    "精神分析检定。每个世界日（1440 分钟）只能尝试一次；成功可清除长期疯狂"
                    "并恢复少量 SAN；永久疯狂/死亡不可恢复。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "actor": {"type": "string"},
                        "target": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                handler_key="coc_psychoanalysis",
                brief="精神分析：每日一次，成功治疗长期疯狂并恢复 SAN。",
            ),
            ToolSpec(
                name="propose_effect",
                description=(
                    "提议修改角色资源；LLM 只提议，引擎裁决并写 effect.* 账本。"
                    "value 与 value_expr 二选一。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "source_type": {"type": "string"},
                        "source_id": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                        "changes": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "enum": [
                                            "hp",
                                            "mp",
                                            "san",
                                            "luck",
                                            "derived.hp",
                                            "derived.mp",
                                            "derived.san",
                                        ]
                                    },
                                    "op": {"enum": ["add", "set"]},
                                    "value": {"type": "integer"},
                                    "value_expr": {"type": "string"},
                                    "reason": {"type": "string"},
                                },
                                "required": ["path", "op"],
                                "additionalProperties": True,
                            },
                        },
                    },
                    "required": ["changes"],
                    "additionalProperties": True,
                },
                handler_key="propose_effect",
                brief="提议 HP/MP/SAN/幸运变化；引擎裁决并记账。",
            ),
            ToolSpec(
                name="npc_repair",
                description=(
                    "玩家用道歉、赔偿或帮忙修复与 NPC 的关系。approach 必须来自 "
                    "run_sheet.npc_trust_policy.repair_actions；赔偿需要 item_id。"
                    "修复会写穿共享世界，并可能解除 npc_betrayed。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "npc_id": {"type": "string"},
                        "approach": {"enum": ["apologize", "compensate", "favor"]},
                        "item_id": {"type": "integer"},
                        "note": {"type": "string"},
                    },
                    "required": ["npc_id", "approach"],
                    "additionalProperties": True,
                },
                handler_key="npc_repair",
                brief="道歉/赔偿/帮忙，修复 NPC 关系。",
            ),
            ToolSpec(
                name="hook_action",
                description=(
                    "玩家明确决定处理某个背景钩子时调用：救出/保护重要之人、"
                    "珍贵之物或意义之地，或放弃/调查它。event_id 必须来自 "
                    "world.hook_events；这是结局判定依据，不要只在叙事里描述。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "event_id": {"type": "string"},
                        "approach": {
                            "enum": [
                                "rescue",
                                "protect",
                                "abandon",
                                "investigate",
                            ]
                        },
                        "note": {"type": "string"},
                    },
                    "required": ["event_id", "approach"],
                    "additionalProperties": True,
                },
                handler_key="hook_action",
                brief="记录玩家对背景钩子的救援/保护/放弃选择。",
            ),
            ToolSpec(
                name="discover_clue",
                description=(
                    "玩家通过调查发现一条线索；clue_id 必须来自 "
                    "world.current_node.clue_ids。核心线索会兜底，奖励线索需要主动发现。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "clue_id": {"type": "string"},
                        "source": {"type": "string"},
                    },
                    "required": ["clue_id"],
                    "additionalProperties": True,
                },
                handler_key="discover_clue",
                brief="发现一条线索并写入已知线索。",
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
                name="item_agent_create",
                description=(
                    "调用道具 Agent 创建道具并写入背包。玩家发现/获得可携带物件、"
                    "关键线索物、或场景中明确出现的道具时，应主动调用本工具，"
                    "而不是只在叙事里描述。session_item 进个人背包；"
                    "key_item 必须绑定节点/线索并进公共背包。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "item_type": {"enum": ["session_item", "key_item"]},
                        "target_container": {"enum": ["personal", "public"]},
                        "recipient_profile_id": {"type": "integer"},
                        "recipient_member_id": {"type": "integer"},
                        "scene": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "uses": {"type": "integer"},
                        "node_id": {"type": "string"},
                        "clue_id": {"type": "string"},
                        "seed": {"type": "integer"},
                        "source_type": {"type": "string"},
                        "source_id": {"type": "string"},
                    },
                    "required": ["item_type"],
                    "additionalProperties": True,
                },
                handler_key="item_agent_create",
                brief="道具 Agent 创建道具并写入个人/公共背包。",
            ),
            ToolSpec(
                name="grant_item",
                description=(
                    "引擎/故事 Agent 直接发放道具（奖励/事件），不经过生成模型。"
                    "session_item 进个人背包，key_item 必须绑定节点/线索并进公共背包。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "item_type": {"enum": ["session_item", "key_item"]},
                        "target_container": {"enum": ["personal", "public"]},
                        "recipient_profile_id": {"type": "integer"},
                        "recipient_member_id": {"type": "integer"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "uses": {"type": "integer"},
                        "node_id": {"type": "string"},
                        "clue_id": {"type": "string"},
                        "effects": {"type": "array"},
                        "source_type": {"type": "string"},
                        "source_id": {"type": "string"},
                    },
                    "required": ["item_type", "name"],
                    "additionalProperties": True,
                },
                handler_key="grant_item",
                brief="直接发放个人/公共道具，不走生成模型。",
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
                    "个人/公共标签，不复制。玩家明确说出或展示个人道具时使用。"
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
                name="trait_grant",
                description=(
                    "给角色添加特质；特质可携带属性效果，效果与特质共存亡。"
                    "永久且带属性的特质只允许硬核房间。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "trait_id": {"type": "string"},
                        "name": {"type": "string"},
                        "scope": {"type": "string"},
                        "adventures": {"type": "integer"},
                        "until_event": {"type": "string"},
                        "effects": {"type": "array"},
                        "visibility": {"enum": ["owner", "table"]},
                        "stacking": {"enum": ["ignore", "replace", "stack", "max"]},
                        "max_stacks": {"type": "integer"},
                        "source_type": {"type": "string"},
                        "source_id": {"type": "string"},
                    },
                    "required": ["name"],
                    "additionalProperties": True,
                },
                handler_key="trait_grant",
                brief="添加角色特质；可带属性效果，永久带属性仅硬核。",
            ),
            ToolSpec(
                name="trait_remove",
                description="移除角色特质，并按账本整体回滚它携带的属性效果。",
                parameters={
                    "type": "object",
                    "properties": {
                        "trait_id": {"type": "string"},
                        "reason": {"type": "string"},
                    },
                    "required": ["trait_id"],
                    "additionalProperties": True,
                },
                handler_key="trait_remove",
                brief="移除特质并回滚其属性效果。",
            ),
            ToolSpec(
                name="trait_expire",
                description="触发事件时移除 until_event:<id> 特质。",
                parameters={
                    "type": "object",
                    "properties": {"event_id": {"type": "string"}},
                    "required": ["event_id"],
                    "additionalProperties": True,
                },
                handler_key="trait_expire",
                brief="按事件解除 until_event 特质。",
            ),
            ToolSpec(
                name="coc_lifecycle",
                description=(
                    "引擎裁决死亡/永久疯狂。AI 只能提议，不能直接写状态；"
                    "死亡要求 HP=0，永久疯狂要求 SAN=0 或已标记触发。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "event": {"enum": ["death", "permanent_madness"]},
                        "reason": {"type": "string"},
                    },
                    "required": ["event"],
                    "additionalProperties": True,
                },
                handler_key="lifecycle",
                brief="提议死亡/永久疯狂，由引擎裁决。",
            ),
            ToolSpec(
                name="coc_condition",
                description="添加/移除角色状态（如临时疯狂、恐惧症）；写入统一 conditions。",
                parameters={
                    "type": "object",
                    "properties": {
                        "condition": {"type": "string"},
                        "add": {"type": "boolean"},
                    },
                    "required": ["condition"],
                    "additionalProperties": True,
                },
                handler_key="condition",
                brief="添加/移除临时状态；写入 conditions。",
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
                brief="移动 token 到相邻区域并揭示。",
            ),
            ToolSpec(
                name="record_world_change",
                description=(
                    "记录叙事中已经发生的持久世界变化，例如门被打开、窗户被撬开、"
                    "灯被移动、NPC 换了位置、物品被拿走、时间明显推进。"
                    "只记录，不掷骰、不推进节点；不要用它代替 move_token/grant_item 等"
                    "已有状态工具，也不要记录纯氛围修辞。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {
                            "type": "string",
                            "description": "自由分类，如 door/window/light/npc/item/time",
                        },
                        "description": {
                            "type": "string",
                            "description": "玩家可观察到的变化，一句话",
                        },
                        "zone_id": {"type": "string"},
                        "npc_id": {"type": "string"},
                        "persistent": {"type": "boolean"},
                    },
                    "required": ["description"],
                    "additionalProperties": True,
                },
                handler_key="record_world_change",
                brief="记录持久世界变化，供后续审计与回放。",
            ),
            ToolSpec(
                name="resolve_node",
                description=(
                    "标记关键节点已解决，并按链接推进或结束本局。"
                    "终局节点必须传 choice，取值来自 world.current_node."
                    "ending_choices；choice 决定结局，检定成败只作为代价。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "node_id": {"type": "string"},
                        "outcome": {"type": "string"},
                        "choice": {
                            "type": "string",
                            "description": (
                                "终局选择 id，必须来自 world.current_node."
                                "ending_choices；非终局节点可省略。"
                            ),
                        },
                    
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
                brief="标记节点已解决并按链接推进；终局需带 choice。",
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
                name="npc_talk",
                description=(
                    "与模组中的 NPC 深入交涉：按 approach 做社交检定，"
                    "并按信任分层返回 NPC 愿意透露的信息。"
                    "只用于 world.npcs 中的模组 NPC；队伍中的真人/AI 同伴属于 party，"
                    "不是 NPC，不要用本工具替同伴回答或发放其暗线/未发现线索。"
                    "涉及 NPC 问答时优先使用本工具，不要自行发放 knowledge 或秘密。"
                    "approach 应根据 character.social 的数值选择最高项；"
                    "不确定时省略，服务端会自动选择最高社交技能。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "npc_id": {"type": "string"},
                        "approach": {
                            "enum": ["persuade", "intimidate", "bargain", "comfort"]
                        },
                        "difficulty": difficulty,
                    },
                    "required": ["npc_id"],
                    "additionalProperties": True,
                },
                handler_key="npc_talk",
                brief="与 NPC 交涉；approach 按 character.social 选最高，省略则自动选；不要自行发放知识或秘密。",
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
                brief="意图不明或需玩家决定时，提一个短问题与选项。",
            ),
            ToolSpec(
                name="send_gm_message",
                description=(
                    "向当前玩家发送一条仅该玩家与主持人可见的密语；"
                    "涉及暗线、私人线索、秘密约定时必须使用，不得写进公开叙事。"
                    "如果需要一个决定，带 options（2–4 个）和 suggested，"
                    "系统会把它升级成可回复的暗线线程；只通知/给线索时不要带 options。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "secret": {"type": "boolean"},
                        "options": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "suggested": {"type": "string"},
                        "deadline_node_id": {"type": "string"},
                        "public_summary": {"type": "string"},
                    },
                    "required": ["text"],
                    "additionalProperties": True,
                },
                handler_key="send_gm_message",
                brief="向当前玩家发私密消息；带 options 时升级为暗线决定线程。",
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
                brief="暗线事件时静默开启线程，立即返回，不阻塞回合。",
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
                brief="向真人 GM 发仅 GM 可见的辅助提示。",
            ),
        )

    # ---- 规则集 SPI 可选钩子（CoC 专属 skill/intent 语义） ----

    def prepare_check_args(self, args: dict[str, Any]) -> dict[str, Any]:
        from app.domain.coc_intents import prepare_check_args

        return prepare_check_args(args)

    def resolve_check_semantics(
        self, sheet: dict[str, Any], args: dict[str, Any], action: str = ""
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        from app.domain.coc_intents import resolve_coc_check

        return resolve_coc_check(sheet, args, action)

    @staticmethod
    def is_auxiliary_check(payload: dict[str, Any]) -> bool:
        return str(payload.get("kind") or "") == "sanity"

    @staticmethod
    def annotate_hidden_check(payload: dict[str, Any]) -> dict[str, Any]:
        annotated = dict(payload)
        annotated["luck_spend"] = None
        annotated["pushable"] = False
        return annotated

    def apply_failure_resource_effects(
        self, sheet: dict[str, Any], effects: dict[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        updated = copy.deepcopy(sheet)
        derived = updated.get("derived") if isinstance(updated.get("derived"), dict) else {}
        applied: list[dict[str, Any]] = []
        for field, delta in effects.items():
            if field not in {"hp", "sanity"}:
                continue
            try:
                delta = int(delta)
            except (TypeError, ValueError):
                continue
            derived_key = "san" if field == "sanity" else "hp"
            before = updated.get(field)
            if before is None:
                before = derived.get(derived_key, 0)
            maximum = updated.get(f"max_{field}")
            if maximum is None:
                maximum = derived.get(f"max_{derived_key}", before)
            after = max(0, min(int(maximum), int(before) + delta))
            updated[field] = after
            derived[derived_key] = after
            applied.append({"field": field, "before": int(before), "after": after})
        if derived:
            updated["derived"] = derived
        return updated, applied

    def intent_skills(self, intent_id: str) -> list[str]:
        from app.domain.coc_intents import INTENTS

        return list((INTENTS.get(str(intent_id or "")) or {}).get("skills") or ())

    def plan_character_context(self, sheet: dict[str, Any]) -> dict[str, Any]:
        from app.domain.coc_skills import social_profile

        return {"social": social_profile(sheet)}

    def recent_check_hint(
        self, events: list[dict[str, Any]], member_id: str
    ) -> dict[str, Any]:
        if not member_id:
            return {}
        for event in reversed(events):
            if str(event.get("type") or "") not in {
                "check.resolved",
                "check.hidden",
                "check.pushed",
                "check.luck_spent",
            }:
                continue
            payload = dict(event.get("payload") or {})
            if str(payload.get("actor_member_id") or "") != member_id:
                continue
            if str(event.get("type") or "") == "check.luck_spent":
                return {}
            if payload.get("hidden") or payload.get("kind") not in {
                "skill",
                "characteristic",
            }:
                return {}
            quote = payload.get("luck_spend")
            luck_spend = dict(quote) if isinstance(quote, dict) else None
            pushable = bool(payload.get("pushable"))
            if not pushable and not (luck_spend and luck_spend.get("eligible")):
                return {}
            return {
                "skill": str(payload.get("skill") or ""),
                "kind": str(payload.get("kind") or ""),
                "roll": payload.get("roll"),
                "target": payload.get("target"),
                "degree": payload.get("degree"),
                "luck_spend": luck_spend,
                "pushable": pushable,
                "luck_label": "幸运",
                "push_label": "推骰",
                "turn_id": str(payload.get("turn_id") or ""),
            }
        return {}

    def keeper_contract(self) -> dict[str, Any] | None:
        from app.rulesets.coc7e.keeper_policy import keeper_contract

        return keeper_contract(self.descriptor.id)

    def expire_madness(
        self,
        repo: Any,
        session: Any,
        room: Any,
        state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        from app.rulesets.coc7e.madness_service import MadnessService

        return MadnessService(repo).expire_for_room(session, room, state)

    def narration_validation_spec(self):
        from app.domain.rulesets.narration_spec import COC_NARRATION_SPEC

        return COC_NARRATION_SPEC

    def resolve_planned_check(
        self,
        tool: str,
        sheet: dict[str, Any],
        args: dict[str, Any],
        action: str = "",
    ) -> dict[str, Any] | None:
        if tool not in {"coc_check", "coc_hidden_check"}:
            return None
        from app.domain.coc_intents import resolve_coc_check
        from app.domain.coc_skills import skill_base

        resolved, _ = resolve_coc_check(sheet, dict(args), action)
        if str(resolved.get("kind") or "skill") == "skill":
            score = int(skill_base(sheet, str(resolved.get("skill") or "")))
        else:
            values = sheet.get("characteristics") or sheet.get("attributes") or {}
            try:
                score = int(values.get(str(resolved.get("skill") or ""), 50))
            except (TypeError, ValueError):
                score = 50
        return {
            "args": resolved,
            "score": score,
            "bucket": "hidden" if tool == "coc_hidden_check" else "public",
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
            "当前使用 CoC 7e 兼容规则（非官方）：技能/属性检定掷 1d100，"
            "掷出 ≤ 目标为成功；困难取半值，极难取五分之一。\n"
            "成功等级：01 大成功，100（或目标<50 时 96-99）大失败。\n"
            "理智检定按模组给定的成功/失败损失扣除 SAN；单次损失 ≥5 触发临时疯狂，"
            "短暂疯狂会按世界时钟的持续时间自动结束；长期疯狂或 SAN 恢复可用精神分析治疗"
            "（每个世界日一次，永久疯狂不可恢复）。\n"
            "战斗为简化回合制：先 coc_combat_start，再按当前行动者用 coc_attack 或 "
            "coc_combat_end_turn；攻击对目标闪避做对抗检定，命中才扣血；不要自行判定命中、伤害或死亡。\n"
            "单次伤害达到重伤阈值会触发重伤并做 CON 保持意识检定；HP 归零进入濒死；"
            "濒死可用 coc_death_save 或急救稳定，每次受伤后急救只能尝试一次。\n"
            "HP/MP/SAN/幸运的变化必须通过工具执行；不要自行修改角色数值。\n"
            "叙事只使用原创内容，不引用第三方规则书原文。"
        )
