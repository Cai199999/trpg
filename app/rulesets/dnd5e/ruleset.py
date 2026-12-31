"""DnD 5e SRD 5.1 核心规则引擎。

范围：六属性/调整值、熟练、d20 检定/豁免、优势劣势、AC/HP、
攻击与暴击伤害、法术位最小闭环、短休/长休。
只使用 SRD 5.1 的通用机制；内容包必须带 CC BY 4.0 署名。
"""

from __future__ import annotations

from app.domain.ruleset_profiles import capabilities_for_ruleset

import copy
from typing import Any, Sequence

from app.rulesets.dnd5e.character_rules import DND_ABILITY_LABELS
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
from app.rulesets.dnd5e.checks import (
    ABILITY_KEYS,
    SKILL_ABILITY,
    SKILL_LABELS,
    ability_modifier,
    proficiency_bonus,
    roll_d20,
    roll_damage,
    save_proficiency,
    skill_proficiency,
)

DEFAULT_DND_CHARACTER: dict[str, Any] = {
    "name": "凯拉·晨风",
    "race": "半精灵",
    "class": "游侠",
    "level": 3,
    "background": "边境哨兵",
    "alignment": "中立善良",
    "abilities": {
        "str": 12,
        "dex": 16,
        "con": 14,
        "int": 10,
        "wis": 13,
        "cha": 11,
    },
    "derived": {
        "ac": 15,
        "initiative": 3,
        "speed": 30,
        "hp": 24,
        "max_hp": 24,
        "temp_hp": 0,
        "hit_dice": "3d10",
        "death_saves": {"successes": 0, "failures": 0},
    },
    "saves": {
        "str": False,
        "dex": True,
        "con": False,
        "int": False,
        "wis": False,
        "cha": False,
    },
    "skills": {
        "perception": "proficient",
        "stealth": "proficient",
        "survival": "proficient",
        "investigation": "none",
    },
    "attacks": [
        {
            "name": "shortsword",
            "ability": "dex",
            "proficient": True,
            "damage": "1d6+3",
            "damage_type": "piercing",
        },
        {
            "name": "longbow",
            "ability": "dex",
            "proficient": True,
            "damage": "1d8+3",
            "damage_type": "piercing",
        },
    ],
    "spells": {
        "ability": "wis",
        "cantrips": ["guidance"],
        "known": ["cure_wounds", "hunter's_mark"],
        "prepared": ["cure_wounds"],
    },
    "slots": {"1": {"max": 3, "used": 0}},
    "features": ["宿敌：兽人", "自然探索者"],
    "conditions": [],
    "equipment": ["短剑", "长弓", "皮甲", "箭袋"],
    "currency": {"gp": 15},
}

DND_DESCRIPTOR = RuleSetDescriptor(
    id="dnd5e_srd",
    name="D&D 5e SRD 5.1（CC BY 4.0）",
    version="5.1",
    engine_key="dnd5e_srd_v1",
    family="dnd",
    character_schema_version="1.0",
    license_name="CC-BY-4.0",
    license_url="https://creativecommons.org/licenses/by/4.0/",
    attribution=(
        "This work includes material taken from the System Reference Document "
        "5.1 by Wizards of the Coast LLC, available under CC BY 4.0."
    ),
    capabilities=capabilities_for_ruleset("dnd5e_srd"),
)


def normalize_character(sheet: dict[str, Any]) -> dict[str, Any]:
    character = copy.deepcopy(sheet)
    abilities = {
        key: int(character.get("abilities", {}).get(key, 10)) for key in ABILITY_KEYS
    }
    level = max(1, int(character.get("level", 1)))
    modifiers = {key: ability_modifier(value) for key, value in abilities.items()}
    prof = proficiency_bonus(level)

    derived = dict(character.get("derived") or {})
    derived.setdefault("ac", 10 + modifiers["dex"])
    derived.setdefault("initiative", modifiers["dex"])
    derived.setdefault("speed", 30)
    derived.setdefault("max_hp", 8 + modifiers["con"] + (level - 1) * 6)
    derived.setdefault("hp", int(derived["max_hp"]))
    derived.setdefault("temp_hp", 0)
    derived.setdefault("hit_dice", f"{level}d10")
    derived.setdefault("death_saves", {"successes": 0, "failures": 0})
    derived["hp"] = max(0, min(int(derived.get("hp", 0)), int(derived["max_hp"])))
    derived["proficiency_bonus"] = prof
    derived["modifiers"] = modifiers

    character["abilities"] = abilities
    character["level"] = level
    character["derived"] = derived
    character.setdefault("saves", {key: False for key in ABILITY_KEYS})
    character.setdefault("skills", {})
    character.setdefault("attacks", [])
    character.setdefault("spells", {})
    character.setdefault("slots", {})
    character.setdefault("conditions", [])
    character.setdefault("equipment", [])
    character.setdefault("currency", {})
    return character


class DnD5eRuleSet:
    descriptor = DND_DESCRIPTOR

    # ---- 角色卡 ----

    def character_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "required": ["name", "abilities", "level"],
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "race": {"type": "string"},
                "class": {"type": "string"},
                "level": {"type": "integer", "minimum": 1, "maximum": 20},
                "background": {"type": "string"},
                "abilities": {
                    "type": "object",
                    "required": list(ABILITY_KEYS),
                    "additionalProperties": {"type": "integer", "minimum": 1},
                },
                "derived": {"type": "object"},
                "saves": {"type": "object"},
                "skills": {"type": "object"},
                "attacks": {"type": "array"},
                "spells": {"type": "object"},
                "slots": {"type": "object"},
                "conditions": {"type": "array"},
                "equipment": {"type": "array"},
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
        for key in ABILITY_KEYS:
            value = normalized["abilities"].get(key)
            if not isinstance(value, int) or not 1 <= value <= 30:
                issues.append(
                    ValidationIssue("ABILITY_INVALID", key, f"属性 {key} 必须在 1-30")
                )
        if level_band and not level_band[0] <= normalized["level"] <= level_band[1]:
            issues.append(
                ValidationIssue(
                    "LEVEL_OUT_OF_BAND",
                    "level",
                    f"等级必须在 {level_band[0]}-{level_band[1]}",
                )
            )
        for skill, value in (normalized.get("skills") or {}).items():
            if value not in {"none", "proficient", "expertise", True, False, 0, 1, 2}:
                issues.append(
                    ValidationIssue(
                        "SKILL_PROFICIENCY_INVALID",
                        f"skills.{skill}",
                        "技能熟练度必须是 none/proficient/expertise",
                    )
                )
        derived = normalized["derived"]
        if derived.get("hp", 0) > derived.get("max_hp", 0):
            issues.append(ValidationIssue("HP_OVERFLOW", "derived.hp", "HP 超上限"))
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
        return normalize_character(DEFAULT_DND_CHARACTER)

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
        if request.kind == "attack":
            return self._attack_check(request, character, rng)
        if request.kind == "spell":
            return self._spell_check(request, character, rng)
        if request.kind == "save":
            return self._save_check(request, character, rng)
        if request.kind == "ability":
            return self._ability_check(request, character, rng)
        return self._skill_check(request, character, rng)

    def _d20_result(
        self,
        rng: DiceRng,
        *,
        bonus: int,
        dc: int,
        advantage: str,
    ) -> tuple[int, tuple[int, ...], int, bool, str]:
        roll, rolls = roll_d20(rng, advantage)
        total = roll + bonus
        success = total >= dc
        if roll == 20:
            degree = "critical"
        elif roll == 1:
            degree = "fumble"
        else:
            degree = "success" if success else "failure"
        return roll, rolls, total, success, degree

    def _skill_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        skill = request.target_key or "perception"
        ability = SKILL_ABILITY.get(skill, "dex")
        mod = ability_modifier(character["abilities"][ability])
        prof_mult = skill_proficiency(character, skill)
        bonus = mod + prof_mult * character["derived"]["proficiency_bonus"]
        dc = int(request.dc if request.dc is not None else 10)
        roll, rolls, total, success, degree = self._d20_result(
            rng, bonus=bonus, dc=dc, advantage=request.advantage
        )
        label = SKILL_LABELS.get(skill, skill)
        detail = (
            f"{label}检定：d20={roll}+{bonus}，合计 {total} vs DC {dc}，"
            f"{'成功' if success else '失败'}"
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=rolls,
            total=total,
            target=dc,
            detail=detail,
            payload={
                "kind": "skill",
                "skill": skill,
                "ability": ability,
                "roll": roll,
                "rolls": list(rolls),
                "bonus": bonus,
                "total": total,
                "dc": dc,
                "degree": degree,
                "success": success,
                "detail": detail,
            },
        )

    def _ability_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        ability = request.target_key or "dex"
        mod = ability_modifier(character["abilities"][ability])
        dc = int(request.dc if request.dc is not None else 10)
        roll, rolls, total, success, degree = self._d20_result(
            rng, bonus=mod, dc=dc, advantage=request.advantage
        )
        detail = (
            f"{ability.upper()} 检定：d20={roll}+{mod}，合计 {total} vs DC {dc}，"
            f"{'成功' if success else '失败'}"
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=rolls,
            total=total,
            target=dc,
            detail=detail,
            payload={
                "kind": "ability",
                "ability": ability,
                "roll": roll,
                "rolls": list(rolls),
                "bonus": mod,
                "total": total,
                "dc": dc,
                "degree": degree,
                "success": success,
                "detail": detail,
            },
        )

    def _save_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        ability = request.target_key or "dex"
        mod = ability_modifier(character["abilities"][ability])
        bonus = mod + (
            save_proficiency(character, ability)
            * character["derived"]["proficiency_bonus"]
        )
        dc = int(request.dc if request.dc is not None else 10)
        roll, rolls, total, success, degree = self._d20_result(
            rng, bonus=bonus, dc=dc, advantage=request.advantage
        )
        detail = (
            f"{ability.upper()} 豁免：d20={roll}+{bonus}，合计 {total} vs DC {dc}，"
            f"{'成功' if success else '失败'}"
        )
        return CheckResult(
            success=success,
            degree=degree,
            rolls=rolls,
            total=total,
            target=dc,
            detail=detail,
            payload={
                "kind": "save",
                "ability": ability,
                "roll": roll,
                "rolls": list(rolls),
                "bonus": bonus,
                "total": total,
                "dc": dc,
                "degree": degree,
                "success": success,
                "detail": detail,
            },
        )

    def _attack_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        attack_name = request.target_key or "shortsword"
        attack = next(
            (
                item
                for item in character.get("attacks", [])
                if item.get("name") == attack_name
            ),
            {
                "name": attack_name,
                "ability": "dex",
                "proficient": True,
                "damage": "1d6",
            },
        )
        ability = attack.get("ability", "dex")
        mod = ability_modifier(character["abilities"][ability])
        bonus = mod + (
            character["derived"]["proficiency_bonus"]
            if attack.get("proficient", True)
            else 0
        )
        ac = int(request.extra.get("ac", request.dc or 10))
        roll, rolls = roll_d20(rng, request.advantage)
        total = roll + bonus
        critical = roll == 20
        hit = critical or (roll != 1 and total >= ac)
        damage = 0
        damage_rolls: tuple[int, ...] = ()
        if hit:
            damage, damage_rolls = roll_damage(
                rng, str(attack.get("damage", "1d6")), critical=critical
            )
        degree = (
            "critical"
            if critical
            else ("fumble" if roll == 1 else ("success" if hit else "failure"))
        )
        detail = (
            f"攻击（{attack_name}）：d20={roll}+{bonus}={total} vs AC {ac}，"
            f"{'命中' if hit else '未命中'}" + (f"，伤害 {damage}" if hit else "")
        )
        return CheckResult(
            success=hit,
            degree=degree,
            rolls=(roll,),
            total=total,
            target=ac,
            detail=detail,
            payload={
                "kind": "attack",
                "attack": attack_name,
                "roll": roll,
                "rolls": list(rolls),
                "bonus": bonus,
                "total": total,
                "ac": ac,
                "critical": critical,
                "hit": hit,
                "damage": damage,
                "damage_rolls": list(damage_rolls),
                "degree": degree,
                "success": hit,
                "detail": detail,
            },
        )

    def _spell_check(
        self, request: CheckRequest, character: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        spell = request.target_key or "spell"
        ability = str(
            request.extra.get("ability")
            or (character.get("spells") or {}).get("ability", "wis")
        )
        mod = ability_modifier(character["abilities"].get(ability, 10))
        bonus = mod + character["derived"]["proficiency_bonus"]
        ac = int(request.extra.get("ac", 10))
        roll, rolls = roll_d20(rng, request.advantage)
        total = roll + bonus
        critical = roll == 20
        hit = critical or (roll != 1 and total >= ac)
        damage = 0
        damage_rolls: tuple[int, ...] = ()
        if hit:
            damage, damage_rolls = roll_damage(
                rng,
                str(request.extra.get("damage", "1d8")),
                critical=critical,
            )
        slot_level = int(request.extra.get("slot_level", 0))
        # slots 记录“已使用”数量，所以消耗一环法术位是 +1。
        effects = (
            (Effect(kind="delta", target=f"slot_{slot_level}", value=1),)
            if slot_level
            else ()
        )
        detail = (
            f"法术攻击（{spell}）：d20={roll}+{bonus}={total} vs AC {ac}，"
            f"{'命中' if hit else '未命中'}" + (f"，伤害 {damage}" if hit else "")
        )
        return CheckResult(
            success=hit,
            degree="critical" if critical else ("success" if hit else "failure"),
            rolls=(roll,),
            total=total,
            target=ac,
            detail=detail,
            effects=effects,
            payload={
                "kind": "spell",
                "spell": spell,
                "roll": roll,
                "total": total,
                "ac": ac,
                "hit": hit,
                "damage": damage,
                "damage_rolls": list(damage_rolls),
                "slot_level": slot_level,
                "detail": detail,
            },
        )

    # ---- 效果 ----

    def apply_effects(
        self,
        actor: dict[str, Any],
        effects: Sequence[Effect],
        ctx: Any = None,
    ) -> EffectResult:
        character = normalize_character(actor)
        derived = character["derived"]
        applied: list[Effect] = []
        rejected: list[dict[str, Any]] = []
        for effect in effects:
            if effect.kind in {"long_rest", "short_rest"}:
                before_hp = int(derived.get("hp", 0))
                if effect.kind == "long_rest":
                    derived["hp"] = int(derived.get("max_hp", 0))
                    derived["temp_hp"] = 0
                    derived["death_saves"] = {"successes": 0, "failures": 0}
                    for slot in (character.get("slots") or {}).values():
                        slot["used"] = 0
                applied.append(
                    Effect(
                        kind=effect.kind,
                        target="rest",
                        value=0,
                        meta={"before": before_hp, "after": derived["hp"]},
                    )
                )
                continue

            field = effect.target
            if effect.kind not in {"delta", "set"}:
                rejected.append({"effect": effect.kind, "reason": "不支持的效果类型"})
                continue
            value = int(effect.value or 0)
            if field in {"hp", "temp_hp"}:
                before = int(derived.get(field, 0))
                maximum = int(derived.get("max_hp", before)) if field == "hp" else 999
                after = before + value if effect.kind == "delta" else value
                after = max(0, min(maximum, after))
                derived[field] = after
            elif field.startswith("slot_"):
                level = field.removeprefix("slot_")
                slot = (character.get("slots") or {}).get(level)
                if slot is None:
                    rejected.append({"effect": field, "reason": "没有该法术位"})
                    continue
                before = int(slot.get("used", 0))
                maximum = int(slot.get("max", 0))
                after = before + value if effect.kind == "delta" else value
                after = max(0, min(maximum, after))
                slot["used"] = after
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
                id="temp_hp",
                label="临时 HP",
                kind="number",
                value=int(derived.get("temp_hp", 0)),
            ),
            FieldSpec(
                id="ac", label="AC", kind="number", value=int(derived.get("ac", 10))
            ),
            FieldSpec(
                id="initiative",
                label="先攻",
                kind="number",
                value=int(derived.get("initiative", 0)),
            ),
            FieldSpec(
                id="speed",
                label="速度",
                kind="number",
                value=int(derived.get("speed", 30)),
                unit="ft",
            ),
        )
        abilities = tuple(
            FieldSpec(
                id=key,
                label=f"{key.upper()} {DND_ABILITY_LABELS.get(key, '')}",
                kind="number",
                value=int(value),
                hint=f"{character['derived']['modifiers'][key]:+d}",
            )
            for key, value in character["abilities"].items()
        )
        skill_rows = []
        for skill, proficiency in (character.get("skills") or {}).items():
            ability = SKILL_ABILITY.get(skill, "dex")
            bonus = ability_modifier(character["abilities"][ability]) + (
                skill_proficiency(character, skill)
                * character["derived"]["proficiency_bonus"]
            )
            skill_rows.append(
                {
                    "id": skill,
                    "label": SKILL_LABELS.get(skill, skill),
                    "value": f"{bonus:+d}",
                    "proficient": proficiency in {"proficient", "expertise"},
                }
            )
        attacks = tuple(
            {
                "id": attack.get("name"),
                "label": attack.get("name"),
                "value": attack.get("damage", ""),
                "proficient": bool(attack.get("proficient", True)),
            }
            for attack in character.get("attacks", [])
        )
        slots = tuple(
            FieldSpec(
                id=f"slot_{level}",
                label=f"{level} 环法术位",
                kind="resource",
                value=int(slot.get("max", 0)) - int(slot.get("used", 0)),
                max_value=int(slot.get("max", 0)),
            )
            for level, slot in (character.get("slots") or {}).items()
        )
        return PanelSpec(
            template="dnd5e_srd.v1",
            title=f"{character.get('name', '冒险者')} · HP "
            f"{derived.get('hp', 0)}/{derived.get('max_hp', 0)} · AC "
            f"{derived.get('ac', 10)}",
            sections=(
                SectionSpec(id="vitals", title="状态", fields=vitals),
                SectionSpec(id="abilities", title="属性", fields=abilities),
                SectionSpec(
                    id="skills", title="技能", kind="table", rows=tuple(skill_rows)
                ),
                SectionSpec(id="attacks", title="攻击", kind="table", rows=attacks),
                SectionSpec(
                    id="spells",
                    title="法术",
                    fields=slots,
                ),
                SectionSpec(
                    id="conditions",
                    title="状态",
                    fields=(
                        FieldSpec(
                            id="conditions",
                            label="状态",
                            kind="tags",
                            value=list(character.get("conditions") or []),
                        ),
                    ),
                ),
                SectionSpec(
                    id="equipment",
                    title="装备",
                    fields=(
                        FieldSpec(
                            id="equipment",
                            label="物品",
                            kind="list",
                            value=list(character.get("equipment") or []),
                        ),
                    ),
                ),
            ),
        )

    def tool_specs(self, *, pack: Any = None) -> Sequence[ToolSpec]:
        advantage = {"enum": ["normal", "advantage", "disadvantage"]}
        return (
            ToolSpec(
                name="roll_dice",
                description="掷骰，表达式如 1d20、2d6+3。",
                parameters={
                    "type": "object",
                    "properties": {"expr": {"type": "string"}},
                    "additionalProperties": True,
                },
                handler_key="roll_dice",
            ),
            ToolSpec(
                name="dnd_check",
                description="d20 技能/属性检定：加上调整值与熟练，对比 DC。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"enum": ["skill", "ability"]},
                        "skill": {"type": "string"},
                        "ability": {"type": "string"},
                        "dc": {"type": "integer"},
                        "advantage": advantage,
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
            ),
            ToolSpec(
                name="dnd_save",
                description="属性豁免：d20 + 调整值 + 豁免熟练，对比 DC。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "save"},
                        "ability": {"type": "string"},
                        "dc": {"type": "integer"},
                        "advantage": advantage,
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
            ),
            ToolSpec(
                name="dnd_attack",
                description="攻击检定：d20 + 攻击加值 vs AC；命中后掷伤害，自然 20 暴击。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "attack"},
                        "attack": {"type": "string"},
                        "ac": {"type": "integer"},
                        "advantage": advantage,
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
            ),
            ToolSpec(
                name="dnd_damage",
                description="对角色造成伤害，例如 delta=-4 扣除 4 HP。",
                parameters={
                    "type": "object",
                    "properties": {
                        "field": {"enum": ["hp", "temp_hp"]},
                        "delta": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                handler_key="effect",
            ),
            ToolSpec(
                name="dnd_cast_spell",
                description="施法：法术攻击对比 AC，并消耗对应环阶法术位。",
                parameters={
                    "type": "object",
                    "properties": {
                        "kind": {"const": "spell"},
                        "spell": {"type": "string"},
                        "ability": {"type": "string"},
                        "slot_level": {"type": "integer"},
                        "ac": {"type": "integer"},
                        "damage": {"type": "string"},
                        "advantage": advantage,
                    },
                    "additionalProperties": True,
                },
                handler_key="check",
            ),
            ToolSpec(
                name="dnd_condition",
                description="添加或移除状态，例如 poisoned、prone。",
                parameters={
                    "type": "object",
                    "properties": {
                        "condition": {"type": "string"},
                        "add": {"type": "boolean"},
                    },
                    "additionalProperties": True,
                },
                handler_key="condition",
            ),
            ToolSpec(
                name="dnd_rest",
                description="短休或长休；长休恢复 HP 与法术位。",
                parameters={
                    "type": "object",
                    "properties": {"rest_type": {"enum": ["short_rest", "long_rest"]}},
                    "additionalProperties": True,
                },
                handler_key="rest",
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
        derived = updated.get("derived") if isinstance(updated.get("derived"), dict) else {}
        applied: list[dict[str, Any]] = []
        for field, delta in effects.items():
            if field not in {"hp", "temp_hp"}:
                continue
            try:
                delta = int(delta)
            except (TypeError, ValueError):
                continue
            before = updated.get(field)
            if before is None:
                before = derived.get(field, 0)
            maximum = derived.get("max_hp", before) if field == "hp" else 999
            after = max(0, min(int(maximum), int(before) + delta))
            updated[field] = after
            derived[field] = after
            applied.append({"field": field, "before": int(before), "after": after})
        if derived:
            updated["derived"] = derived
        return updated, applied

    def narration_validation_spec(self):
        from app.domain.rulesets.narration_spec import DND_NARRATION_SPEC

        return DND_NARRATION_SPEC

    def resolve_planned_check(
        self,
        tool: str,
        sheet: dict[str, Any],
        args: dict[str, Any],
        action: str = "",
    ) -> dict[str, Any] | None:
        if tool != "dnd_check":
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
            "当前使用 D&D 5e SRD 5.1 规则（CC BY 4.0）：检定掷 d20 + 属性调整值 + "
            "熟练加值，对比 DC；攻击对比 AC。\n"
            "优势/劣势掷两次 d20 取高/低；自然 20 攻击必中且暴击，自然 1 必失。\n"
            "HP、临时 HP、法术位与状态必须通过工具修改；长休恢复 HP 与法术位。\n"
            "只使用 SRD 5.1 范围内的通用机制与内容，并保留 CC BY 4.0 署名。"
        )
