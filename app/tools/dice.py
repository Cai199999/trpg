import random
import re
from dataclasses import dataclass


@dataclass
class RollResult:
    expr: str
    rolls: list[int]
    modifier: int
    total: int


_DICE_RE = re.compile(r"^\s*(?:(\d+)\s*[dD]\s*(\d+))(?:\s*([+-]\s*\d+))?\s*$")


def roll_dice(expr: str, seed: int | None = None) -> RollResult:
    """解析并执行 NdM±K，返回明细。"""
    match = _DICE_RE.match(expr)
    if not match:
        raise ValueError(f"非法骰子表达式：{expr}")
    count = int(match.group(1) or 1)
    sides = int(match.group(2))
    modifier_text = match.group(3) or "0"
    modifier = int(modifier_text.replace(" ", ""))
    if count <= 0 or sides <= 0 or count > 100 or sides > 1000:
        raise ValueError(f"骰子范围非法：{expr}")
    rng = random.Random(seed)
    rolls = [rng.randint(1, sides) for _ in range(count)]
    total = sum(rolls) + modifier
    return RollResult(expr=expr, rolls=rolls, modifier=modifier, total=total)


def check_d100(target: int, dc: int, seed: int | None = None) -> tuple[int, bool]:
    """百分骰 roll-under：掷出 ≤ 目标且 ≤ DC 为成功。"""
    rng = random.Random(seed)
    roll = rng.randint(1, 100)
    return roll, roll <= target and roll <= dc
