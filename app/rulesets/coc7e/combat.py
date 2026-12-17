"""CoC 7e 简化回合制战斗的规则适配。

只实现：
- 攻击对闪避的对抗检定（比较成功等级，同级比较掷出值）；
- 命中后掷伤害并加伤害加值；
- 敌方简化默认属性（模型/模组未给出时用作兜底）。

不包含护甲减伤与复杂武器特性。
"""

from __future__ import annotations

from typing import Any

from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.states import state_from_result
from app.rulesets.coc7e.checks import (
    degree_label,
    is_success,
    opposed_result,
    roll_d100,
    success_level,
)

# 简化敌方默认值：模型/模组未提供时使用；可在工具参数中逐个覆盖。
DEFAULT_ENEMY_PROFILE: dict[str, Any] = {
    "hp": 10,
    "dex": 50,
    "attack_skill": 40,
    "dodge": 25,
    "damage": "1d4",
    "skill": "fighting_brawl",
}

# 简化重伤/濒死规则参数。
COMBAT_RULES: dict[str, Any] = {
    "dying_loss_per_round": 1,
    "first_aid_heal": 1,
}


def _roll_damage(rng: DiceRng, expr: str) -> tuple[int, list[int]]:
    text = str(expr or "").strip()
    if not text or text == "0":
        return 0, []
    result = rng.roll(text)
    return max(0, int(result.total)), list(result.rolls)


def resolve_opposed_attack(
    *,
    attacker_target: int,
    defender_target: int,
    attacker_damage: str,
    attacker_bonus_damage: str = "0",
    defender_bonus_dice: int = 0,
    attacker_label: str = "攻击",
    defender_label: str = "闪避",
    rng: DiceRng,
) -> dict[str, Any]:
    """一次攻击与防守的简化对抗。

    命中条件：攻击方检定成功，且对抗结果由攻击方获胜。
    双方都失败时视为未命中；同级成功时按掷出值高者获胜（沿用 opposed_result）。
    """
    attacker_roll, attacker_candidates = roll_d100(rng)
    defender_roll, defender_candidates = roll_d100(
        rng, bonus_dice=max(0, int(defender_bonus_dice or 0))
    )
    attacker_degree = success_level(attacker_roll, int(attacker_target))
    defender_degree = success_level(defender_roll, int(defender_target))
    attacker_success = is_success(attacker_degree)
    defender_success = is_success(defender_degree)
    winner = opposed_result(
        attacker_degree, attacker_roll, defender_degree, defender_roll
    )
    hit = attacker_success and winner == "actor"
    damage = 0
    damage_rolls: list[int] = []
    bonus_rolls: list[int] = []
    if hit:
        base_damage, damage_rolls = _roll_damage(rng, attacker_damage)
        bonus_damage, bonus_rolls = _roll_damage(rng, attacker_bonus_damage)
        damage = max(1, base_damage + bonus_damage)
    result_degree = attacker_degree if hit else (
        "fumble" if attacker_degree == "fumble" else "failure"
    )
    detail = (
        f"{attacker_label}掷出 {attacker_roll}/{int(attacker_target)}"
        f"（{degree_label(attacker_degree)}），"
        f"{defender_label}掷出 {defender_roll}/{int(defender_target)}"
        f"（{degree_label(defender_degree)}）；"
        + (f"命中，伤害 {damage}" if hit else "被闪避/未命中")
    )
    return {
        "attacker_roll": attacker_roll,
        "attacker_candidates": list(attacker_candidates),
        "attacker_target": int(attacker_target),
        "attacker_degree": attacker_degree,
        "attacker_success": attacker_success,
        "defender_roll": defender_roll,
        "defender_candidates": list(defender_candidates),
        "defender_target": int(defender_target),
        "defender_degree": defender_degree,
        "defender_success": defender_success,
        "opposed_winner": winner,
        "hit": hit,
        "damage": damage,
        "damage_rolls": damage_rolls,
        "bonus_rolls": bonus_rolls,
        "degree": result_degree,
        "success": hit,
        "state": state_from_result(result_degree, hit),
        "detail": detail,
    }
