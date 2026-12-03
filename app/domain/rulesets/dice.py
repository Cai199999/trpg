"""可注入随机源的骰子核心。

规则引擎通过 DiceRng 取得随机数：
- 测试可固定 seed，得到确定性结果；
- 生产可每次创建新实例，或复用房间级 seed；
- 不在这里解释成功/失败，只负责产生骰面。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

_DICE_RE = re.compile(r"^\s*(?:(\d+)\s*)?[dD]\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$")


@dataclass(frozen=True)
class DiceRoll:
    expr: str
    rolls: tuple[int, ...]
    modifier: int
    total: int


class DiceRng:
    """骰子随机源。

    seed 为 None 或 0 时使用系统随机源（正常游玩）；
    seed 为正整数时用于测试/回放，保证结果可复现。
    """

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(None if seed == 0 else seed)

    def die(self, sides: int) -> int:
        if sides <= 0:
            raise ValueError(f"骰面必须大于 0：{sides}")
        return self._rng.randint(1, sides)

    def d100(self) -> int:
        return self.die(100)

    def d20(self) -> int:
        return self.die(20)

    def roll(self, expr: str) -> DiceRoll:
        """解析并执行 NdM±K，返回明细。"""
        match = _DICE_RE.match(expr)
        if not match:
            raise ValueError(f"非法骰子表达式：{expr}")
        count = int(match.group(1) or 1)
        sides = int(match.group(2))
        sign = match.group(3) or "+"
        modifier = int(match.group(4) or 0) * (-1 if sign == "-" else 1)
        if count <= 0 or sides <= 0 or count > 100 or sides > 1000:
            raise ValueError(f"骰子范围非法：{expr}")
        rolls = tuple(self.die(sides) for _ in range(count))
        return DiceRoll(
            expr=expr,
            rolls=rolls,
            modifier=modifier,
            total=sum(rolls) + modifier,
        )
