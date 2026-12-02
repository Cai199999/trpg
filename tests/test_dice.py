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


def test_check_d100_success_boundary() -> None:
    roll, success = check_d100(target=100, dc=100, seed=7)
    assert 1 <= roll <= 100
    assert success is True
