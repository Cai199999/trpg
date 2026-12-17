"""CoC 7e 判定核心：d100 roll-under、成功等级、奖励/惩罚骰、对抗。

只实现机制，不包含任何官方规则书文本或表格。
"""

from __future__ import annotations

from app.domain.rulesets.dice import DiceRng

# 成功等级由低到高；用于对抗检定比较。
DEGREE_RANK = {
    "fumble": 0,
    "failure": 1,
    "regular": 2,
    "hard": 3,
    "extreme": 4,
    "critical": 5,
}


def roll_d100(
    rng: DiceRng, bonus_dice: int = 0, penalty_dice: int = 0
) -> tuple[int, tuple[int, ...]]:
    """掷百分骰。

    - 单位骰共享；
    - 奖励骰：额外十位骰取最小；
    - 惩罚骰：额外十位骰取最大；
    - 00 视为 100。
    """
    net = int(bonus_dice) - int(penalty_dice)
    extra = abs(net)
    tens = [rng.die(10) - 1 for _ in range(1 + extra)]
    if net > 0:
        chosen = min(tens)
    elif net < 0:
        chosen = max(tens)
    else:
        chosen = tens[0]
    units = rng.die(10) - 1
    candidates = tuple(tens_value * 10 + units or 100 for tens_value in tens)
    roll = chosen * 10 + units or 100
    return roll, candidates


def success_level(roll: int, target: int) -> str:
    """按 CoC 7e 成功等级判定。"""
    if roll == 1:
        return "critical"
    if roll == 100 or (target < 50 and roll >= 96):
        return "fumble"
    if target > 0 and roll <= target // 5:
        return "extreme"
    if target > 0 and roll <= target // 2:
        return "hard"
    if roll <= target:
        return "regular"
    return "failure"


def is_success(degree: str) -> bool:
    return degree not in {"failure", "fumble"}


def degree_label(degree: str) -> str:
    return {
        "critical": "大成功",
        "extreme": "极难成功",
        "hard": "困难成功",
        "regular": "常规成功",
        "failure": "失败",
        "fumble": "大失败",
    }.get(degree, degree)


def opposed_result(
    actor_degree: str, actor_roll: int, opponent_degree: str, opponent_roll: int
) -> str:
    """对抗检定：成功等级高者胜；同级比较掷出值，高者胜；全同则平局。"""
    actor_rank = DEGREE_RANK.get(actor_degree, 0)
    opponent_rank = DEGREE_RANK.get(opponent_degree, 0)
    if actor_rank != opponent_rank:
        return "actor" if actor_rank > opponent_rank else "opponent"
    if actor_roll != opponent_roll:
        return "actor" if actor_roll > opponent_roll else "opponent"
    return "tie"


def luck_spend_quote(
    *,
    kind: str,
    roll: int,
    target: int,
    degree: str,
    luck_available: int,
) -> dict | None:
    """花幸运报价：只允许把普通失败改为常规成功。

    不适用于大失败、理智/对抗/攻击检定；点数不接负值。
    按掷出值与目标值的差值计算，目标值必须大于 0。
    """
    if kind not in {"skill", "characteristic"}:
        return None
    if degree != "failure":
        return None
    roll = int(roll)
    target = int(target)
    if target <= 0 or roll <= target:
        return None
    cost = roll - target
    available = int(luck_available or 0)
    return {
        "eligible": True,
        "cost": cost,
        "roll": roll,
        "target": target,
        "result_degree": "regular",
        "luck_available": available,
        "affordable": available >= cost,
    }


def pushable_check(*, kind: str, degree: str) -> bool:
    """推骰资格：仅失败的技能检定（大失败不可推），每次检定只推一次。"""
    return kind == "skill" and degree == "failure"
