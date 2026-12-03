"""故事实例化：每次开局都生成独立的 session 故事，不复用全局模板状态。

预设模组只作为“模板”；房间拿到的是深拷贝 + 本局 seed + 本局细节。
"""

from __future__ import annotations

import copy
import secrets
from dataclasses import dataclass
from typing import Any

# 每局从这些细节里取一条，避免所有房间的叙事完全一致。
SESSION_DETAILS = (
    "雨比往常更密，远处有不合季节的雷声。",
    "海风里带着铁锈味，灯火比平时暗了一截。",
    "钟声或潮声里混着一段听不清的低语。",
    "空气潮湿得反常，纸页和木头都像刚泡过水。",
    "月亮被云压得很低，影子比人先动。",
    "有人在你来之前就已经到过这里，留下了一串湿脚印。",
)


@dataclass(frozen=True)
class StoryInstance:
    id: str
    seed: int
    detail: str


class StoryService:
    def instantiate(
        self, run_sheet: dict[str, Any], *, seed: int | None = None
    ) -> dict[str, Any]:
        """深拷贝模组并注入本局实例信息。"""
        seed = seed if seed is not None else secrets.randbelow(1_000_000)
        data = copy.deepcopy(run_sheet)
        detail = SESSION_DETAILS[seed % len(SESSION_DETAILS)]
        instance_id = f"{data.get('id', 'story')}-{seed:06d}"
        data["instance"] = {
            "id": instance_id,
            "seed": seed,
            "detail": detail,
        }
        opening = data.get("opening")
        if opening:
            data["opening"] = f"{opening}（本局细节：{detail}）"
        return data
