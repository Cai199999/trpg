import random
from dataclasses import dataclass

from app.domain.rulesets.dice import DiceRng


@dataclass
class RollResult:
    expr: str
    rolls: list[int]
    modifier: int
    total: int


def roll_dice(expr: str, seed: int | None = None) -> RollResult:
    """与规则引擎共用解析器，支持 1d3+1d6、2d6+3 等多段表达式。"""
    result = DiceRng(seed).roll(expr)
    return RollResult(
        expr=result.expr,
        rolls=list(result.rolls),
        modifier=result.modifier,
        total=result.total,
    )


def check_d100(target: int, dc: int, seed: int | None = None) -> tuple[int, bool]:
    """百分骰 roll-under：掷出 ≤ 目标且 ≤ DC 为成功。"""
    rng = random.Random(seed)
    roll = rng.randint(1, 100)
    return roll, roll <= target and roll <= dc
