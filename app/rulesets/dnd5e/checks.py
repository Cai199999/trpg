"""DnD 5e SRD 5.1 判定核心：d20、优势/劣势、技能映射、伤害骰。

只实现 SRD 5.1 的通用机制，不复制 SRD 之外的官方文本。
"""

from __future__ import annotations

import re

from app.domain.rulesets.dice import DiceRng

ABILITY_KEYS = ("str", "dex", "con", "int", "wis", "cha")

SKILL_ABILITY = {
    "athletics": "str",
    "acrobatics": "dex",
    "sleight_of_hand": "dex",
    "stealth": "dex",
    "arcana": "int",
    "history": "int",
    "investigation": "int",
    "nature": "int",
    "religion": "int",
    "animal_handling": "wis",
    "insight": "wis",
    "medicine": "wis",
    "perception": "wis",
    "survival": "wis",
    "deception": "cha",
    "intimidation": "cha",
    "performance": "cha",
    "persuasion": "cha",
}

SKILL_LABELS = {
    "athletics": "运动",
    "acrobatics": "体操",
    "sleight_of_hand": "巧手",
    "stealth": "隐匿",
    "arcana": "奥秘",
    "history": "历史",
    "investigation": "调查",
    "nature": "自然",
    "religion": "宗教",
    "animal_handling": "驯兽",
    "insight": "洞悉",
    "medicine": "医药",
    "perception": "察觉",
    "survival": "生存",
    "deception": "欺瞒",
    "intimidation": "威吓",
    "performance": "表演",
    "persuasion": "说服",
}

_DAMAGE_RE = re.compile(r"^\s*(?:(\d+)\s*)?[dD]\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$")


def ability_modifier(score: int) -> int:
    return (int(score) - 10) // 2


def proficiency_bonus(level: int) -> int:
    return 2 + max(0, int(level) - 1) // 4


def roll_d20(rng: DiceRng, advantage: str = "normal") -> tuple[int, tuple[int, ...]]:
    """优势/劣势掷两次取高/低；同时存在时视为正常。"""
    if advantage in {"advantage", "disadvantage"}:
        rolls = (rng.d20(), rng.d20())
        chosen = max(rolls) if advantage == "advantage" else min(rolls)
        return chosen, rolls
    roll = rng.d20()
    return roll, (roll,)


def roll_damage(
    rng: DiceRng, expr: str, *, critical: bool = False
) -> tuple[int, tuple[int, ...]]:
    """解析 NdM±K；暴击时伤害骰翻倍，修正值只加一次。"""
    match = _DAMAGE_RE.match(str(expr))
    if not match:
        # 纯数值伤害，例如 "3"。
        try:
            return int(str(expr).strip()), ()
        except ValueError as exc:
            raise ValueError(f"非法伤害表达式：{expr}") from exc
    count = int(match.group(1) or 1)
    sides = int(match.group(2))
    sign = match.group(3) or "+"
    modifier = int(match.group(4) or 0) * (-1 if sign == "-" else 1)
    dice_count = count * (2 if critical else 1)
    rolls = tuple(rng.die(sides) for _ in range(dice_count))
    return sum(rolls) + modifier, rolls


def skill_proficiency(sheet: dict, skill: str) -> int:
    """返回熟练倍率：0 不熟练，1 熟练，2 专精。"""
    value = (sheet.get("skills") or {}).get(skill, "none")
    if value in {"expertise", 2}:
        return 2
    if value in {"proficient", 1, True}:
        return 1
    return 0


def save_proficiency(sheet: dict, ability: str) -> int:
    return 1 if (sheet.get("saves") or {}).get(ability) else 0
