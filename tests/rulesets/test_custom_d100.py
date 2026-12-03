from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest
from app.rulesets.custom_d100.common import clone_default_character
from app.rulesets.custom_d100.v1 import CustomD100V1
from app.rulesets.custom_d100.v2 import CustomD100V2


def test_v2_uses_mechanics_difficulty_tiers() -> None:
    engine = CustomD100V2()
    mechanics = {"difficulty_tiers": {"regular": 1.0, "hard": 0.5, "extreme": 0.2}}

    hard = engine.resolve_check(
        CheckRequest(
            kind="skill",
            target_key="athletics",
            difficulty="hard",
            dc=50,
            extra={"mechanics": mechanics},
        ),
        clone_default_character(),
        DiceRng(7),
    )
    regular = engine.resolve_check(
        CheckRequest(
            kind="skill",
            target_key="athletics",
            difficulty="regular",
            dc=50,
            extra={"mechanics": mechanics},
        ),
        clone_default_character(),
        DiceRng(7),
    )

    assert regular.target == 95
    assert hard.target == 48  # 95 * 0.5 = 47.5，四舍五入到 48
    assert hard.payload["tier"] == 0.5
    assert hard.payload["ruleset_version"] == "2.0"


def test_v1_keeps_legacy_target() -> None:
    engine = CustomD100V1()
    result = engine.resolve_check(
        CheckRequest(kind="skill", target_key="athletics", dc=50),
        clone_default_character(),
        DiceRng(7),
    )

    assert result.target == 95
    assert result.payload["skill"] == "athletics"
