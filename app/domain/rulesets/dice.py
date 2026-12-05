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

_TERM_RE = re.compile(r"\s*([+-]?)\s*(?:(\d+)\s*[dD]\s*(\d+)|(\d+))")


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
        """解析并执行多段骰子表达式，如 1d3+1d6、2d6+3、1d8-1。"""
        text = str(expr or "").strip()
        if not text:
            raise ValueError(f"非法骰子表达式：{expr}")
        terms: list[tuple[str, int, int, int]] = []
        position = 0
        while position < len(text):
            match = _TERM_RE.match(text, position)
            if not match:
                raise ValueError(f"非法骰子表达式：{expr}")
            sign = -1 if match.group(1) == "-" else 1
            if match.group(3) is not None:
                terms.append(
                    ("dice", sign, int(match.group(2) or 1), int(match.group(3)))
                )
            else:
                terms.append(("flat", sign, int(match.group(4)), 0))
            position = match.end()
        if not any(term[0] == "dice" for term in terms):
            raise ValueError(f"非法骰子表达式：{expr}")

        rolls: list[int] = []
        modifier = 0
        total_dice = 0
        for kind, sign, first, second in terms:
            if kind == "flat":
                modifier += sign * first
                continue
            count, sides = first, second
            if count <= 0 or sides <= 0 or count > 100 or sides > 1000:
                raise ValueError(f"骰子范围非法：{expr}")
            total_dice += count
            if total_dice > 100:
                raise ValueError(f"骰子范围非法：{expr}")
            rolls.extend(sign * self.die(sides) for _ in range(count))
        return DiceRoll(
            expr=expr,
            rolls=tuple(rolls),
            modifier=modifier,
            total=sum(rolls) + modifier,
        )
