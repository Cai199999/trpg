from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, Effect
from app.infrastructure.content.loader import ContentPackLoader
from app.rulesets.dnd5e.checks import (
    ability_modifier,
    proficiency_bonus,
    roll_d20,
    roll_damage,
)
from app.rulesets.dnd5e.ruleset import DnD5eRuleSet, normalize_character


def _ranger() -> dict:
    return ContentPackLoader().get("core_dnd5e_srd", "1.0.0").pregen("ranger").sheet


def test_modifiers_and_proficiency() -> None:
    assert ability_modifier(10) == 0
    assert ability_modifier(16) == 3
    assert ability_modifier(8) == -1
    assert proficiency_bonus(1) == 2
    assert proficiency_bonus(5) == 3
    assert proficiency_bonus(9) == 4


def test_normalize_fills_derived_and_modifiers() -> None:
    character = normalize_character(_ranger())
    derived = character["derived"]

    assert derived["proficiency_bonus"] == 2
    assert derived["modifiers"]["dex"] == 3
    assert derived["ac"] == 15
    assert derived["max_hp"] == 24


def test_advantage_and_disadvantage_pick_expected_die() -> None:
    _, rolls = roll_d20(DiceRng(7), "normal")
    advantage, advantage_rolls = roll_d20(DiceRng(7), "advantage")
    disadvantage, disadvantage_rolls = roll_d20(DiceRng(7), "disadvantage")

    assert len(rolls) == 1
    assert advantage == max(advantage_rolls)
    assert disadvantage == min(disadvantage_rolls)
    assert advantage >= disadvantage


def test_skill_check_uses_proficiency() -> None:
    engine = DnD5eRuleSet()
    result = engine.resolve_check(
        CheckRequest(kind="skill", target_key="persuasion", dc=12),
        normalize_character(_ranger()),
        DiceRng(7),
    )

    assert result.success is True
    assert result.payload["bonus"] == 2
    assert result.payload["total"] == result.payload["roll"] + 2


def test_save_uses_save_proficiency() -> None:
    engine = DnD5eRuleSet()
    result = engine.resolve_check(
        CheckRequest(kind="save", target_key="dex", dc=10),
        normalize_character(_ranger()),
        DiceRng(7),
    )

    assert result.payload["bonus"] == 5  # dex +3, proficient +2
    assert result.payload["total"] == result.payload["roll"] + 5


def test_attack_hits_and_rolls_damage() -> None:
    engine = DnD5eRuleSet()
    result = engine.resolve_check(
        CheckRequest(
            kind="attack",
            target_key="shortsword",
            extra={"ac": 13},
        ),
        normalize_character(_ranger()),
        DiceRng(7),
    )

    assert result.success is True
    assert result.payload["total"] == 16
    assert result.payload["damage"] > 0


def test_critical_damage_doubles_dice_not_modifier() -> None:
    normal_total, normal_rolls = roll_damage(DiceRng(7), "1d6+3")
    crit_total, crit_rolls = roll_damage(DiceRng(7), "1d6+3", critical=True)

    assert len(normal_rolls) == 1
    assert len(crit_rolls) == 2
    assert crit_total == sum(crit_rolls) + 3
    assert normal_total == sum(normal_rolls) + 3


def test_spell_consumes_slot_and_long_rest_restores() -> None:
    engine = DnD5eRuleSet()
    character = normalize_character(_ranger())

    result = engine.resolve_check(
        CheckRequest(
            kind="spell",
            target_key="fire_bolt",
            extra={"slot_level": 1, "ac": 10, "damage": "1d8"},
        ),
        character,
        DiceRng(7),
    )
    applied = engine.apply_effects(character, result.effects)
    assert applied.actor["slots"]["1"]["used"] == 1

    rested = engine.apply_effects(
        applied.actor, [Effect(kind="long_rest", target="rest")]
    )
    assert rested.actor["slots"]["1"]["used"] == 0
    assert rested.actor["derived"]["hp"] == rested.actor["derived"]["max_hp"]


def test_panel_and_tools() -> None:
    engine = DnD5eRuleSet()
    panel = engine.build_panel(normalize_character(_ranger()), state={})
    assert panel.template == "dnd5e_srd.v1"
    assert {section.id for section in panel.sections} >= {
        "vitals",
        "abilities",
        "attacks",
    }
    labels = {field.label for section in panel.sections for field in section.fields}
    assert "STR 力量" in labels
    assert "WIS 感知" in labels

    names = {spec.name for spec in engine.tool_specs()}
    assert {"dnd_check", "dnd_save", "dnd_attack", "dnd_rest"} <= names
