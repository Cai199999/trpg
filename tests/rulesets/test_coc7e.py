from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, Effect
from app.infrastructure.content.loader import ContentPackLoader
from app.rulesets.coc7e.checks import is_success, roll_d100, success_level
from app.rulesets.coc7e.ruleset import CoC7eRuleSet, normalize_character


def _reporter() -> dict:
    return ContentPackLoader().get("core_coc7e", "1.0.0").pregen("reporter").sheet


def test_bonus_and_penalty_pick_expected_tens() -> None:
    normal, _ = roll_d100(DiceRng(7))
    bonus, bonus_candidates = roll_d100(DiceRng(7), bonus_dice=1)
    penalty, penalty_candidates = roll_d100(DiceRng(7), penalty_dice=1)

    assert 1 <= normal <= 100
    assert bonus == min(bonus_candidates)
    assert penalty == max(penalty_candidates)
    assert bonus <= penalty


def test_success_levels() -> None:
    assert success_level(1, 60) == "critical"
    assert success_level(100, 60) == "fumble"
    assert success_level(96, 40) == "fumble"
    assert success_level(12, 60) == "extreme"
    assert success_level(30, 60) == "hard"
    assert success_level(60, 60) == "regular"
    assert success_level(61, 60) == "failure"
    assert is_success("regular") and not is_success("fumble")


def test_derive_values_from_characteristics() -> None:
    character = normalize_character(_reporter())
    derived = character["derived"]

    assert derived["max_hp"] == (55 + 60) // 10
    assert derived["max_mp"] == 60 // 5
    assert derived["san"] == 60
    assert derived["max_san"] == 99
    assert derived["dodge"] == 55 // 2


def test_validate_character_rejects_bad_characteristics() -> None:
    engine = CoC7eRuleSet()
    assert engine.validate_character(_reporter()).ok

    broken = _reporter()
    broken["characteristics"]["str"] = 0
    report = engine.validate_character(broken)
    assert not report.ok
    assert any(issue.code == "CHARACTERISTIC_INVALID" for issue in report.issues)


def test_attack_supports_multi_dice_damage_expression() -> None:
    engine = CoC7eRuleSet()
    character = normalize_character(_reporter())
    character["skills"]["fighting_brawl"] = 99

    result = engine.resolve_check(
        CheckRequest(
            kind="attack",
            target_key="fighting_brawl",
            extra={"damage": "1d3+1d6"},
        ),
        character,
        DiceRng(7),
    )

    assert result.success is True
    assert result.payload["damage"] >= 2


def test_sanity_check_produces_loss_effect() -> None:
    engine = CoC7eRuleSet()
    character = normalize_character(_reporter())
    character["derived"]["san"] = 30
    character["derived"]["max_san"] = 99

    result = engine.resolve_check(
        CheckRequest(
            kind="sanity",
            extra={"success_loss": 0, "failure_loss": 5},
        ),
        character,
        DiceRng(7),
    )

    assert result.success is False
    assert result.payload["loss"] == 5
    assert result.payload["temporary_insanity"] is True
    assert result.effects[0].target == "san"
    assert result.effects[0].value == -5


def test_apply_effects_clamps_resources() -> None:
    engine = CoC7eRuleSet()
    character = normalize_character(_reporter())

    dropped = engine.apply_effects(character, [Effect("delta", "hp", -100)])
    assert dropped.actor["derived"]["hp"] == 0

    healed = engine.apply_effects(character, [Effect("delta", "hp", 100)])
    assert healed.actor["derived"]["hp"] == healed.actor["derived"]["max_hp"]


def test_panel_and_tools() -> None:
    engine = CoC7eRuleSet()
    panel = engine.build_panel(normalize_character(_reporter()), state={})
    assert panel.template == "coc7e.v1"
    assert {section.id for section in panel.sections} >= {
        "vitals",
        "skills",
        "combat",
    }
    labels = {field.label for section in panel.sections for field in section.fields}
    assert "STR 力量" in labels
    assert "DEX 敏捷" in labels

    names = {spec.name for spec in engine.tool_specs()}
    assert {"coc_check", "coc_sanity_check", "coc_attack", "coc_damage"} <= names
