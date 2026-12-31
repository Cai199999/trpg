"""规则集能力矩阵与模式档案（单一真源，供应用/领域层能力判断）。

设计目的：
- 把散落的 `ruleset_id == "coc7e"` / `!= "coc7e"` / `dnd5e_srd` 分支收口为
  能力（capabilities）与数据化模式档案，后续 DnD/自定义做大扩展时不再改共享流程；
- 只描述静态配置与行为开关，不访问数据库、不实现规则引擎逻辑；
- 未登记的规则集回退到旧有的“通用/d100”默认行为，保持向后兼容。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

COC_CAPABILITIES: tuple[str, ...] = (
    "skills",
    "sanity",
    "combat",
    "opposed",
    "keeper_contract",
    "plan_social_profile",
    "npc_trust_gating",
    "coc_tools",
    "coc_check_resolution",
    "spend_luck",
    "push_check",
    "coc_hp_conditions",
    "sanity_madness",
)
DND_CAPABILITIES: tuple[str, ...] = ("abilities", "saves", "combat", "spells", "rest")
CUSTOM_CAPABILITIES: tuple[str, ...] = ("skills", "resources")

_RESCUE_SEDATIVE: dict[str, Any] = {
    "name": "镇静剂",
    "description": "一支用旧的注射剂，能让发抖的手暂时停下来。",
    "uses": 1,
    "effects": [
        {"path": "derived.san", "op": "add", "value_expr": "1d3"}
    ],
}
_RESCUE_HEALING_POTION: dict[str, Any] = {
    "name": "治疗药水",
    "description": "一瓶还带着药草味的红色液体，能在危急时稳住伤口。",
    "uses": 1,
    "effects": [
        {"path": "derived.hp", "op": "add", "value_expr": "1d4+1"}
    ],
}


@dataclass(frozen=True)
class RuleSetProfile:
    ruleset_id: str
    family: str = "custom"
    host_label: str = "GM"
    capabilities: tuple[str, ...] = ()
    stat_group: str = "attributes"
    story_default_tags: tuple[str, ...] = (
        "mystery",
        "dark",
        "investigation",
    )
    story_skill_table: tuple[tuple[str, int], ...] = (
        ("investigation", 50),
        ("athletics", 50),
        ("psychology", 50),
        ("occult", 40),
        ("spot_hidden", 50),
    )
    story_skill_attributes: dict[str, str] = field(
        default_factory=lambda: {
            "investigation": "int",
            "athletics": "str",
            "psychology": "int",
            "occult": "int",
            "spot_hidden": "int",
            "listen": "int",
        }
    )
    story_attribute_keys: tuple[str, ...] = ("str", "dex", "int", "con", "cha")
    story_attribute_base: int = 8
    story_attribute_key_min: int = 10
    story_attribute_recommended: int = 12
    story_rescue_item: dict[str, Any] = field(
        default_factory=lambda: dict(_RESCUE_SEDATIVE)
    )
    story_failure_effect: str = "sanity"
    story_requires_san_triggers: bool = True
    # 生成故事中异常/压力触发的检定类型（规则集声明；DnD 不生成触发）
    story_trigger_check_kind: str = "sanity"
    story_grid_map: bool = False
    story_check_action: dict[str, Any] = field(
        default_factory=lambda: {
            "tool": "check_skill",
            "args": {"skill": "{skill}", "dc": "{dc}"},
        }
    )
    skill_alias_overrides: dict[str, str] = field(default_factory=dict)
    default_skill: str = "investigation"
    general_investigation_skills: tuple[tuple[str, int], ...] = ()
    content_license_requirements: tuple[str, ...] = ()
    keeper_contract_id: str = ""


COC_PROFILE = RuleSetProfile(
    ruleset_id="coc7e",
    family="coc",
    host_label="KP",
    capabilities=COC_CAPABILITIES,
    stat_group="characteristics",
    story_default_tags=("cosmic_horror", "dark", "investigation"),
    story_skill_table=(
        ("spot_hidden", 50),
        ("psychology", 45),
        ("library_use", 50),
        ("occult", 40),
        ("fighting_brawl", 45),
    ),
    story_skill_attributes={
        "spot_hidden": "int",
        "psychology": "pow",
        "library_use": "edu",
        "occult": "int",
        "fighting_brawl": "str",
        "athletics": "str",
        "dodge": "dex",
        "listen": "int",
    },
    story_attribute_keys=("str", "con", "siz", "dex", "app", "int", "pow", "edu"),
    story_attribute_base=40,
    story_attribute_key_min=45,
    story_attribute_recommended=50,
    story_rescue_item=dict(_RESCUE_SEDATIVE),
    story_failure_effect="sanity",
    story_requires_san_triggers=True,
    story_grid_map=False,
    story_check_action={
        "tool": "coc_check",
        "args": {"kind": "skill", "skill": "{skill}", "difficulty": "regular"},
    },
    skill_alias_overrides={"investigation": "spot_hidden"},
    default_skill="spot_hidden",
    general_investigation_skills=(
        ("spot_hidden", 50),
        ("library_use", 50),
        ("listen", 50),
    ),
    content_license_requirements=("compatibility_notice",),
    keeper_contract_id="coc_keeper_v1",
)

DND_PROFILE = RuleSetProfile(
    ruleset_id="dnd5e_srd",
    family="dnd",
    host_label="DM",
    capabilities=DND_CAPABILITIES,
    stat_group="abilities",
    story_default_tags=("fantasy", "epic", "combat"),
    story_skill_table=(
        ("investigation", 12),
        ("insight", 12),
        ("perception", 13),
        ("arcana", 13),
        ("athletics", 13),
    ),
    story_skill_attributes={
        "investigation": "int",
        "insight": "wis",
        "perception": "wis",
        "arcana": "int",
        "athletics": "str",
        "persuasion": "cha",
        "stealth": "dex",
        "survival": "wis",
        "history": "int",
    },
    story_attribute_keys=("str", "dex", "con", "int", "wis", "cha"),
    story_attribute_base=8,
    story_attribute_key_min=10,
    story_attribute_recommended=12,
    story_rescue_item=dict(_RESCUE_HEALING_POTION),
    story_failure_effect="hp",
    story_requires_san_triggers=False,
    story_trigger_check_kind="",
    story_grid_map=True,
    story_check_action={
        "tool": "dnd_check",
        "args": {"kind": "skill", "skill": "{skill}", "dc": "{dc}"},
    },
    skill_alias_overrides={},
    default_skill="investigation",
    general_investigation_skills=(
        ("investigation", 12),
        ("perception", 13),
        ("insight", 12),
    ),
    content_license_requirements=("cc-by-4.0", "notice", "url"),
)

CUSTOM_PROFILE = RuleSetProfile(
    ruleset_id="custom_d100",
    family="custom",
    host_label="GM",
    capabilities=CUSTOM_CAPABILITIES,
    stat_group="attributes",
    story_default_tags=("mystery", "dark", "investigation"),
    story_skill_table=(
        ("investigation", 50),
        ("athletics", 50),
        ("psychology", 50),
        ("occult", 40),
        ("spot_hidden", 50),
    ),
    story_skill_attributes={
        "investigation": "int",
        "athletics": "str",
        "psychology": "int",
        "occult": "int",
        "spot_hidden": "int",
        "listen": "int",
    },
    story_attribute_keys=("str", "dex", "int", "con", "cha"),
    story_attribute_base=8,
    story_attribute_key_min=10,
    story_attribute_recommended=12,
    story_rescue_item=dict(_RESCUE_SEDATIVE),
    story_failure_effect="sanity",
    story_requires_san_triggers=True,
    story_grid_map=False,
    story_check_action={
        "tool": "check_skill",
        "args": {"skill": "{skill}", "dc": "{dc}"},
    },
    skill_alias_overrides={},
    default_skill="investigation",
    general_investigation_skills=(("investigation", 50), ("listen", 50)),
    content_license_requirements=(),
)

DEFAULT_PROFILE = RuleSetProfile(ruleset_id="")

RULE_SET_PROFILES: dict[str, RuleSetProfile] = {
    "coc7e": COC_PROFILE,
    "dnd5e_srd": DND_PROFILE,
    "custom_d100": CUSTOM_PROFILE,
}


def profile_for_ruleset(ruleset_id: str | None) -> RuleSetProfile:
    return RULE_SET_PROFILES.get(str(ruleset_id or "").strip(), DEFAULT_PROFILE)


def capabilities_for_ruleset(ruleset_id: str | None) -> tuple[str, ...]:
    return profile_for_ruleset(ruleset_id).capabilities


def supports_capability(source: Any, capability: str) -> bool:
    """source 可为 ruleset_id、RuleSetDescriptor 或 RuleSet 实例。"""
    token = str(capability or "").strip()
    if not token:
        return False
    if isinstance(source, str) or source is None:
        return token in capabilities_for_ruleset(source)
    descriptor = getattr(source, "descriptor", None)
    if descriptor is not None:
        caps = getattr(descriptor, "capabilities", ()) or ()
        if caps:
            return token in frozenset(str(item) for item in caps)
        return token in capabilities_for_ruleset(
            str(getattr(descriptor, "id", "") or "")
        )
    caps = getattr(source, "capabilities", None)
    if caps is not None:
        return token in frozenset(str(item) for item in caps)
    return False


def _render_template(value: Any, *, skill: str, dc: int) -> Any:
    if isinstance(value, str):
        return value.replace("{skill}", str(skill)).replace("{dc}", str(dc))
    if isinstance(value, dict):
        return {
            key: _render_template(item, skill=skill, dc=dc)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_render_template(item, skill=skill, dc=dc) for item in value]
    if value == "{dc}":
        return dc
    return value


def story_check_action_for(
    ruleset_id: str | None, skill: str, threshold: int
) -> dict[str, Any]:
    """按规则集档案生成 Mock 剧本里的检定工具调用模板。"""
    profile = profile_for_ruleset(ruleset_id)
    rendered = _render_template(
        profile.story_check_action, skill=str(skill), dc=int(threshold)
    )
    # 保持与旧实现完全一致的 int 阈值类型。
    args = rendered.get("args") if isinstance(rendered, dict) else {}
    if isinstance(args, dict) and "dc" in args:
        try:
            args["dc"] = int(args["dc"])
        except (TypeError, ValueError):
            args["dc"] = int(threshold)
    return dict(rendered or {})
