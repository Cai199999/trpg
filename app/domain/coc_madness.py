"""CoC 疯狂表：只提供数据与确定性选择，不绑定具体模组。

- 短暂疯狂（Bout of Madness）：单次理智损失 ≥5 时触发；
- 长期疯狂（Indefinite Insanity）：单局累计损失达到初始 SAN 的 20% 时触发；
- 永久疯狂：SAN 归零或引擎裁决。
"""

from __future__ import annotations

import random
from typing import Any

# 简化恢复规则（原创数值，不引用官方规则书原文）。
RECOVERY_RULES: dict[str, Any] = {
    "therapy_interval_min": 1440,
    "san_recovery": "1d3",
}


def schedule_bout(bout: dict[str, Any], world_clock_min: int) -> dict[str, Any]:
    """给短暂疯狂补上开始与到期世界时钟，用于运行时自动恢复。"""
    scheduled = dict(bout)
    started = int(world_clock_min or 0)
    duration = max(1, int(scheduled.get("duration_min") or 5))
    scheduled["started_world_clock_min"] = started
    scheduled["expires_world_clock_min"] = started + duration
    return scheduled


def bout_expired(bout: Any, world_clock_min: int) -> bool:
    """短暂疯狂是否已到世界时钟到期时间。"""
    if not isinstance(bout, dict):
        return False
    expires = bout.get("expires_world_clock_min")
    if expires is None:
        return False
    return int(world_clock_min or 0) >= int(expires)

BOUTS = (
    {
        "id": "amnesia",
        "name": "失忆",
        "duration_min": 10,
        "description": "你回过神来时，已经想不起刚才发生了什么。",
    },
    {
        "id": "flight",
        "name": "逃跑",
        "duration_min": 5,
        "description": "你转身就跑，直到远离那个东西才停下。",
    },
    {
        "id": "screaming",
        "name": "尖叫",
        "duration_min": 5,
        "description": "你控制不住地尖叫，直到嗓子发不出声音。",
    },
    {
        "id": "paralysis",
        "name": "僵直",
        "duration_min": 5,
        "description": "你僵在原地，连眨眼都做不到。",
    },
    {
        "id": "violence",
        "name": "暴力冲动",
        "duration_min": 5,
        "description": "你只想砸碎眼前的一切，包括靠近你的人。",
    },
    {
        "id": "hallucination",
        "name": "幻觉",
        "duration_min": 10,
        "description": "你看见的东西并不在那里，但你无法说服自己。",
    },
)

LONG_TERM = (
    {
        "id": "nightmares",
        "name": "反复噩梦",
        "description": "你每晚都回到那个地方，醒来时疲惫得像没睡过。",
    },
    {
        "id": "phobia_dark",
        "name": "黑暗恐惧",
        "description": "你开始害怕没有灯的房间。",
    },
    {
        "id": "phobia_water",
        "name": "水声恐惧",
        "description": "听到滴水声时，你会不由自主地屏住呼吸。",
    },
    {
        "id": "mania_ritual",
        "name": "仪式执念",
        "description": "你反复检查墙上的痕迹，想确认那是不是一个名字。",
    },
    {
        "id": "paranoia",
        "name": "被注视感",
        "description": "你总觉得有一双眼睛从看不见的地方看着你。",
    },
)


def pick_bout(seed: str) -> dict[str, Any]:
    rng = random.Random(str(seed or "bout"))
    return dict(rng.choice(BOUTS))


def pick_long_term(seed: str) -> dict[str, Any]:
    rng = random.Random(str(seed or "long"))
    return dict(rng.choice(LONG_TERM))
