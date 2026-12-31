"""规则集能力矩阵 / 模式档案测试：零行为变更的规则集分支外提。"""

from __future__ import annotations

from app.application.story_generator_service import StoryGeneratorService
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.ruleset_profiles import (
    COC_CAPABILITIES,
    DND_CAPABILITIES,
    CUSTOM_CAPABILITIES,
    capabilities_for_ruleset,
    profile_for_ruleset,
    story_check_action_for,
    supports_capability,
)
from app.rulesets.coc7e.ruleset import CoC7eRuleSet
from app.rulesets.custom_d100.v1 import CustomD100V1
from app.rulesets.dnd5e.ruleset import DnD5eRuleSet


def test_profiles_and_descriptors_share_capability_matrix() -> None:
    assert capabilities_for_ruleset("coc7e") == COC_CAPABILITIES
    assert capabilities_for_ruleset("dnd5e_srd") == DND_CAPABILITIES
    assert capabilities_for_ruleset("custom_d100") == CUSTOM_CAPABILITIES
    assert CoC7eRuleSet().descriptor.capabilities == COC_CAPABILITIES
    assert DnD5eRuleSet().descriptor.capabilities == DND_CAPABILITIES
    assert CustomD100V1().descriptor.capabilities == CUSTOM_CAPABILITIES

    coc = CoC7eRuleSet()
    dnd = DnD5eRuleSet()
    custom = CustomD100V1()
    assert supports_capability("coc7e", "keeper_contract") is True
    assert supports_capability("dnd5e_srd", "keeper_contract") is False
    assert supports_capability(coc, "sanity_madness") is True
    assert supports_capability(dnd.descriptor, "coc_tools") is False
    assert supports_capability(custom, "skills") is True
    assert supports_capability("unknown_ruleset", "skills") is False


def test_profile_values_preserve_existing_mode_behavior() -> None:
    coc = profile_for_ruleset("coc7e")
    dnd = profile_for_ruleset("dnd5e_srd")
    custom = profile_for_ruleset("custom_d100")
    unknown = profile_for_ruleset("unknown")
    assert coc.stat_group == "characteristics"
    assert dnd.stat_group == "abilities"
    assert custom.stat_group == "attributes"
    assert coc.story_default_tags == ("cosmic_horror", "dark", "investigation")
    assert dnd.story_default_tags == ("fantasy", "epic", "combat")
    assert custom.story_default_tags == ("mystery", "dark", "investigation")
    assert coc.story_grid_map is False and dnd.story_grid_map is True
    assert coc.story_failure_effect == "sanity"
    assert dnd.story_failure_effect == "hp"
    assert coc.story_rescue_item["name"] == "镇静剂"
    assert dnd.story_rescue_item["name"] == "治疗药水"
    assert coc.story_requires_san_triggers is True
    assert dnd.story_requires_san_triggers is False
    assert custom.story_requires_san_triggers is True
    assert coc.skill_alias_overrides == {"investigation": "spot_hidden"}
    assert coc.default_skill == "spot_hidden"
    assert dnd.default_skill == "investigation"
    assert unknown.story_default_tags == ("mystery", "dark", "investigation")
    assert unknown.story_skill_table[0] == ("investigation", 50)
    assert unknown.general_investigation_skills == ()
    assert master_label_for_ruleset("coc7e") == "KP"
    assert master_label_for_ruleset("dnd5e_srd") == "DM"
    assert master_label_for_ruleset("custom_d100") == "GM"


def test_story_profile_renders_checks_and_requirements_without_branches() -> None:
    coc_check = story_check_action_for("coc7e", "spot_hidden", 50)
    assert coc_check == {
        "tool": "coc_check",
        "args": {"kind": "skill", "skill": "spot_hidden", "difficulty": "regular"},
    }
    dnd_check = story_check_action_for("dnd5e_srd", "perception", 13)
    assert dnd_check == {
        "tool": "dnd_check",
        "args": {"kind": "skill", "skill": "perception", "dc": 13},
    }
    custom_check = story_check_action_for("custom_d100", "listen", 50)
    assert custom_check == {
        "tool": "check_skill",
        "args": {"skill": "listen", "dc": 50},
    }
    unknown_check = story_check_action_for("unknown", "investigation", 30)
    assert unknown_check == {
        "tool": "check_skill",
        "args": {"skill": "investigation", "dc": 30},
    }

    service = StoryGeneratorService()
    assert service._node_skill("coc7e", 0) == ("spot_hidden", 50)
    assert service._node_skill("dnd5e_srd", 2) == ("perception", 13)
    assert service._node_skill("custom_d100", 0) == ("investigation", 50)
    assert service._failure_effects("coc7e", False) == {"sanity": -1}
    assert service._failure_effects("dnd5e_srd", True) == {"hp": -2}
    assert service._failure_effects("custom_d100", False) == {"sanity": -1}
    coc_req = service._character_requirements(
        "coc7e", [{"skill_index": 0, "pressure": "normal"}]
    )
    assert "siz" in coc_req["minimums"]
    assert coc_req["minimums"]["int"] == 45
    dnd_req = service._character_requirements(
        "dnd5e_srd", [{"skill_index": 0, "pressure": "normal"}]
    )
    assert "wis" in dnd_req["minimums"]
    assert dnd_req["minimums"]["int"] == 10
    custom_req = service._character_requirements(
        "custom_d100", [{"skill_index": 0, "pressure": "normal"}]
    )
    assert custom_req["minimums"]["int"] == 10
    assert custom_req["minimums"]["str"] == 8
    assert service._node_session_items(
        "dnd5e_srd", {"pressure": "high"}, is_finale=False
    )[0]["name"] == "治疗药水"
    assert service._node_session_items(
        "coc7e", {"pressure": "low"}, is_finale=False
    ) == []


def test_shared_tool_kernel_has_no_coc_terms_and_spi_hooks_work() -> None:
    from pathlib import Path

    from app.application.host_plan_service import HostPlanService
    from app.domain.rulesets.spi import resolve_planned_check
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet
    from app.rulesets.custom_d100.v1 import CustomD100V1
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet
    from app.tools.registry import ToolRegistry

    source = Path("app/tools/registry.py").read_text(encoding="utf-8").lower()
    for term in ("coc7e", "coc_", "sanity", "luck", "push_check", "mythos"):
        assert term not in source, f"shared kernel leaked term: {term}"

    coc = CoC7eRuleSet()
    dnd = DnD5eRuleSet()
    custom = CustomD100V1()
    sheet = {
        "name": "调查员",
        "characteristics": {"int": 70, "dex": 50},
        "skills": {"spot_hidden": 60, "listen": 50, "investigation": 40},
    }
    coc_plan = resolve_planned_check(
        coc, "coc_hidden_check", sheet, {"kind": "skill", "skill": "listen"}, "听"
    )
    assert coc_plan is not None
    assert coc_plan["bucket"] == "hidden"
    assert coc_plan["score"] == 50
    assert resolve_planned_check(
        coc, "coc_check", sheet, {"kind": "skill", "intent": "listen_eavesdrop"}, ""
    )["args"]["skill"] == "listen"
    dnd_plan = resolve_planned_check(
        dnd,
        "dnd_check",
        {"skills": {"perception": 14}, "abilities": {"wis": 12}},
        {"kind": "skill", "skill": "perception"},
    )
    assert dnd_plan == {
        "args": {"kind": "skill", "skill": "perception"},
        "score": 14,
        "bucket": "public",
    }
    custom_plan = resolve_planned_check(
        custom,
        "check_skill",
        {"skills": {"listen": 55}},
        {"skill": "listen", "dc": 50},
    )
    assert custom_plan["score"] == 55
    assert custom_plan["bucket"] == "public"
    assert resolve_planned_check(coc, "roll_dice", sheet, {}) is None

    class _Ctx:
        ruleset = coc
        action = "听"
        room_character = None

        class session:
            pass

    # 去重逻辑对规则集钩子透明：只保留同桶最高分检定。
    service = HostPlanService(repo=None)
    calls = [
        {"tool": "coc_check", "args": {"kind": "skill", "skill": "listen"}},
        {"tool": "coc_check", "args": {"kind": "skill", "skill": "spot_hidden"}},
        {"tool": "roll_dice", "args": {"expr": "1d100"}},
    ]
    # 记录兜底：房间中无 member 时回退当前行动者 sheet。
    import app.application.host_plan_service as host_mod

    original = service.check_sheet_for_actor
    service.check_sheet_for_actor = lambda _ctx, _actor: sheet  # type: ignore[method-assign]
    kept = service.dedupe_check_calls(calls, _Ctx())
    assert [item["tool"] for item in kept] == ["coc_check", "roll_dice"]
    assert kept[0]["args"]["skill"] == "spot_hidden"
    service.check_sheet_for_actor = original  # type: ignore[method-assign]

    # 组合根绑定后实例拥有 CoC handler，但归属模块在 rulesets/coc7e。
    from app.infrastructure.db.repository import GameRepository

    registry = ToolRegistry(GameRepository())
    assert getattr(registry, "_handle_coc_spend_luck").__module__ == (
        "app.rulesets.coc7e.tool_hooks"
    )
    assert getattr(registry, "_handle_npc_talk").__module__ == (
        "app.rulesets.coc7e.npc_tools"
    )


def test_world_plugin_has_no_coc_terms_and_failure_resources_are_ruleset_owned() -> None:
    from pathlib import Path

    from app.domain.rulesets.spi import apply_failure_resource_effects
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet
    from app.rulesets.custom_d100.v1 import CustomD100V1
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet

    source = Path("app/tools/plugins/world.py").read_text(encoding="utf-8").lower()
    for term in ("sanity", "permanent_madness", "coc7e", "luck", "push"):
        assert term not in source, f"generic world plugin leaked term: {term}"

    coc_sheet = {
        "sanity": 50,
        "max_sanity": 99,
        "derived": {"hp": 10, "max_hp": 12, "san": 50, "max_san": 99},
    }
    coc_sheet, coc_applied = apply_failure_resource_effects(
        CoC7eRuleSet(), coc_sheet, {"sanity": -2, "hp": -1}
    )
    assert coc_sheet["sanity"] == 48
    assert coc_sheet["derived"]["san"] == 48
    assert coc_sheet["derived"]["hp"] == 9
    assert [item["field"] for item in coc_applied] == ["sanity", "hp"]

    dnd_sheet = {"derived": {"hp": 20, "max_hp": 24}}
    dnd_sheet, dnd_applied = apply_failure_resource_effects(
        DnD5eRuleSet(), dnd_sheet, {"hp": -4}
    )
    assert dnd_sheet["derived"]["hp"] == 16
    assert dnd_applied == [{"field": "hp", "before": 20, "after": 16}]

    custom_sheet = {"hp": 10, "max_hp": 12, "sanity": 40, "max_sanity": 55}
    custom_sheet, custom_applied = apply_failure_resource_effects(
        CustomD100V1(), custom_sheet, {"sanity": -3}
    )
    assert custom_sheet["sanity"] == 37
    assert custom_applied == [{"field": "sanity", "before": 40, "after": 37}]


def test_character_rules_adapter_is_coc_owned_and_kernel_has_no_coc_import() -> None:
    from pathlib import Path

    from app.domain.rulesets.spi import character_rules_for_slot
    from app.rulesets.coc7e.character_rules import CocCharacterRulesAdapter

    from app.rulesets.custom_d100.character_rules import CustomCharacterRulesAdapter
    from app.rulesets.dnd5e.character_rules import DndCharacterRulesAdapter

    assert isinstance(character_rules_for_slot("coc"), CocCharacterRulesAdapter)
    assert isinstance(character_rules_for_slot("dnd"), DndCharacterRulesAdapter)
    assert isinstance(
        character_rules_for_slot("custom"), CustomCharacterRulesAdapter
    )
    for path in (
        "app/application/character_agent_service.py",
        "app/application/character_agent_rules_mixin.py",
    ):
        source = Path(path).read_text(encoding="utf-8")
        assert "app.domain.coc_skills" not in source
        assert "COC_SKILL" not in source
    adapter = CocCharacterRulesAdapter()
    sheet = {
        "occupation": "记者",
        "characteristics": {"int": 70, "edu": 75, "str": 50, "con": 50, "dex": 50, "app": 50, "pow": 50, "siz": 50},
        "skills": {"spot_hidden": 60},
    }
    assert adapter.skill_points_text(sheet, {}) .startswith("技能点：")
    assert adapter.raised_skills(sheet) == ["spot_hidden"]


def test_narration_validator_resource_spec_is_ruleset_owned() -> None:
    from pathlib import Path

    from app.application.narration_validator import NarrationValidator
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet
    from app.rulesets.custom_d100.v1 import CustomD100V1
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet

    source = Path("app/application/narration_validator.py").read_text(
        encoding="utf-8"
    ).lower()
    for term in ("sanity", " san", "理智", "幸运", "疯狂"):
        assert term not in source, f"narration validator leaked term: {term}"

    dnd_sheet = {"derived": {"hp": 20, "max_hp": 24}}
    dnd = NarrationValidator().inspect(
        "你的 HP 变成 99；你彻底疯了。",
        sheet=dnd_sheet,
        state={"clock_min": 10},
        run_sheet={},
        ruleset=DnD5eRuleSet(),
    )
    assert any(issue["code"] == "state.number_mismatch" for issue in dnd.issues)
    assert not any(issue["code"] == "state.insanity_mismatch" for issue in dnd.issues)

    custom_sheet = {"hp": 10, "sanity": 50, "inventory": []}
    custom = NarrationValidator().inspect(
        "你的理智变成 99。",
        sheet=custom_sheet,
        state={"clock_min": 10},
        run_sheet={},
        ruleset=CustomD100V1(),
    )
    assert any(issue["code"] == "state.number_mismatch" for issue in custom.issues)

    coc_sheet = {"derived": {"hp": 10, "san": 50}}
    coc = NarrationValidator().inspect(
        "你的 SAN 变成 99，而且你彻底疯了。",
        sheet=coc_sheet,
        state={"clock_min": 10},
        run_sheet={},
        ruleset=CoC7eRuleSet(),
    )
    codes = {issue["code"] for issue in coc.issues}
    assert {"state.number_mismatch", "state.insanity_mismatch"} <= codes


def test_evaluation_default_ruleset_comes_from_configured_mode() -> None:
    from app.application.mode_config import default_eval_ruleset_id
    from app.config import settings

    original = settings.default_eval_mode
    try:
        settings.default_eval_mode = "dnd"
        assert default_eval_ruleset_id() == "dnd5e_srd"
        settings.default_eval_mode = "custom"
        assert default_eval_ruleset_id() == "custom_d100"
        settings.default_eval_mode = "unknown"
        assert default_eval_ruleset_id() in {
            "coc7e",
            "dnd5e_srd",
            "custom_d100",
        }
    finally:
        settings.default_eval_mode = original


def test_character_agent_kernel_has_no_slot_branches() -> None:
    from pathlib import Path

    for path in (
        "app/application/character_agent_service.py",
        "app/application/character_agent_rules_mixin.py",
    ):
        source = Path(path).read_text(encoding="utf-8")
        for term in (
            'slot == "coc"',
            'slot == "dnd"',
            '"coc":',
            '"dnd":',
            "coc_skills",
            "COC_SKILL",
        ):
            assert term not in source, f"{path} still has mode branch: {term}"


def test_kp_assist_state_resources_are_ruleset_declared() -> None:
    from app.application.kp_assist_quality_service import (
        check_gm_assist_output,
        validate_state_patch,
    )
    from app.rulesets.coc7e.ruleset import CoC7eRuleSet
    from app.rulesets.dnd5e.ruleset import DnD5eRuleSet

    coc = CoC7eRuleSet()
    dnd = DnD5eRuleSet()
    assert any(
        issue["code"] == "assist.state_mutation_claim"
        for issue in check_gm_assist_output("将 SAN 改为 0。", ruleset=coc)
    )
    assert not any(
        issue["code"] == "assist.state_mutation_claim"
        for issue in check_gm_assist_output("将 SAN 改为 0。", ruleset=dnd)
    )
    assert any(
        issue["code"] == "assist.state_mutation_claim"
        for issue in check_gm_assist_output("将 HP 改为 0。", ruleset=dnd)
    )
    patch = [{"op": "replace", "path": "/san", "value": 0}]
    assert validate_state_patch(patch, ruleset=coc) == []
    assert any(
        issue["code"] == "state.patch_invalid"
        for issue in validate_state_patch(patch, ruleset=dnd)
    )


def test_story_hazard_triggers_have_canonical_field_and_legacy_alias() -> None:
    from app.domain.story_graph import normalize_generated_outline
    from app.domain.story_triggers import (
        HAZARD_TRIGGERS_FIELD,
        LEGACY_TRIGGERS_FIELD,
        get_story_triggers,
        set_story_triggers,
    )

    outline = {
        "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
        "key_nodes": [{"id": "kn_01", "title": "入口", "links": []}],
        "clues": [],
        "conclusions": [],
        "endings": [],
        HAZARD_TRIGGERS_FIELD: [
            {
                "id": "hz_01",
                "node_id": "kn_01",
                "trigger": "在入口直面异常征兆",
                "mechanism_ref": "入口异常与失踪者有关",
                "failure_effect": "陷入压力",
                "recovery_condition": "离开并核对线索",
            }
        ],
    }
    normalized = normalize_generated_outline(outline, ruleset_id="coc7e")
    assert HAZARD_TRIGGERS_FIELD in normalized
    assert LEGACY_TRIGGERS_FIELD in normalized
    assert normalized[HAZARD_TRIGGERS_FIELD] == normalized[LEGACY_TRIGGERS_FIELD]
    assert get_story_triggers(normalized)[0]["id"] == "hz_01"

    legacy_only = {
        "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
        "key_nodes": [{"id": "kn_01", "title": "入口", "links": []}],
        "clues": [],
        "conclusions": [],
        "endings": [],
        LEGACY_TRIGGERS_FIELD: [
            {
                "id": "legacy_01",
                "node_id": "kn_01",
                "trigger": "旧字段触发",
                "mechanism_ref": "机制绑定",
            }
        ],
    }
    normalized_legacy = normalize_generated_outline(legacy_only, ruleset_id="coc7e")
    assert normalized_legacy[HAZARD_TRIGGERS_FIELD][0]["id"] == "legacy_01"
    assert normalized_legacy[LEGACY_TRIGGERS_FIELD][0]["id"] == "legacy_01"

    container: dict = {}
    set_story_triggers(container, [{"id": "a"}])
    assert container[HAZARD_TRIGGERS_FIELD] == container[LEGACY_TRIGGERS_FIELD]
    assert get_story_triggers(container) == [{"id": "a"}]
