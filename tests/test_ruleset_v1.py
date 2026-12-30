from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, Effect
from app.infrastructure.content.loader import ContentPackLoader
from app.rulesets.custom_d100.common import clone_default_character
from app.rulesets.custom_d100.v1 import CustomD100V1
from app.rulesets.custom_d100.v2 import CustomD100V2


def test_v1_and_v2_have_distinct_descriptors() -> None:
    assert CustomD100V1.descriptor.version == "1.0"
    assert CustomD100V2.descriptor.version == "2.0"
    assert CustomD100V1.descriptor.engine_key != CustomD100V2.descriptor.engine_key


def test_validate_character_accepts_default_and_rejects_bad_hp() -> None:
    engine = CustomD100V1()
    assert engine.validate_character(clone_default_character()).ok

    broken = clone_default_character()
    broken["hp"] = 99
    report = engine.validate_character(broken)
    assert not report.ok
    assert any(issue.code == "HP_OVERFLOW" for issue in report.issues)


def test_check_is_deterministic_roll_under() -> None:
    engine = CustomD100V1()
    result = engine.resolve_check(
        CheckRequest(kind="skill", target_key="athletics", dc=50),
        clone_default_character(),
        DiceRng(7),
    )

    assert result.rolls == (42,)
    assert result.success is True
    assert "42" in result.detail
    assert result.payload["skill"] == "athletics"


def test_effect_clamps_to_zero_and_max() -> None:
    engine = CustomD100V1()
    sheet = clone_default_character()

    dropped = engine.apply_effects(sheet, [Effect("delta", "hp", -100)])
    assert dropped.actor["hp"] == 0

    healed = engine.apply_effects(sheet, [Effect("delta", "hp", 100)])
    assert healed.actor["hp"] == sheet["max_hp"]


def test_initial_state_uses_first_key_node() -> None:
    module = (
        ContentPackLoader().get("custom_lighthouse", "1.0.0").module("lighthouse_30")
    )
    state = CustomD100V1().initial_state(module.data)

    assert state["current_node_id"] == "kn_01"
    assert state["resolved_nodes"] == []
    assert state["turn_count"] == 0


def test_panel_and_tools_are_present() -> None:
    engine = CustomD100V1()
    panel = engine.build_panel(clone_default_character(), state={})
    assert panel.template == "custom_d100.v1"
    assert {section.id for section in panel.sections} >= {"vitals", "skills"}
    labels = {field.label for section in panel.sections for field in section.fields}
    assert "STR 力量" in labels

    names = {spec.name for spec in engine.tool_specs()}
    assert names == {
        "roll_dice",
        "check_skill",
        "move_token",
        "update_character",
        "form_conclusion",
        "use_item",
        "share_item",
        "resolve_node",
        "propose_story_chain",
        "ask_player",
        "send_gm_message",
        "send_gm_note",
        "open_secret_thread",
    }
