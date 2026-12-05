from app.domain.rulesets.dice import DiceRng
from app.tools.dice import check_d100, roll_dice


def test_roll_dice_with_modifier() -> None:
    result = roll_dice("2d6+3", seed=7)
    assert result.expr == "2d6+3"
    assert len(result.rolls) == 2
    assert all(1 <= roll <= 6 for roll in result.rolls)
    assert result.total == sum(result.rolls) + 3


def test_roll_dice_rejects_bad_expression() -> None:
    try:
        roll_dice("d")
    except ValueError:
        return
    raise AssertionError("非法表达式应该报错")


def test_roll_dice_supports_multiple_dice_terms() -> None:
    result = roll_dice("1d3+1d6", seed=7)
    assert len(result.rolls) == 2
    assert result.modifier == 0
    assert result.total == sum(result.rolls)


def test_dice_rng_supports_mixed_terms() -> None:
    result = DiceRng(7).roll("2d6+1d4+3")
    assert len(result.rolls) == 3
    assert result.modifier == 3
    assert result.total == sum(result.rolls) + 3


def test_dice_rng_still_rejects_bad_expression() -> None:
    try:
        DiceRng(7).roll("1d6x2")
    except ValueError:
        return
    raise AssertionError("非法表达式应该报错")


def test_check_d100_success_boundary() -> None:
    roll, success = check_d100(target=100, dc=100, seed=7)
    assert 1 <= roll <= 100
    assert success is True
