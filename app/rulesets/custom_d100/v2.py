"""自定义 d100 v2：同一引擎家族的新版本。

第一版重点是“规则可更新”：
- v1/v2 同时注册、可并存；
- 房间绑定版本，旧房间不随默认版本变化；
- v2 的难度档位由内容包 mechanics 配置驱动，不写死在引擎里。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, CheckResult
from app.rulesets.custom_d100.v1 import (
    DEFAULT_DC,
    DEFAULT_SKILL,
    DEFAULT_SKILL_TARGET,
    V1_DESCRIPTOR,
    CustomD100V1,
)

V2_DESCRIPTOR = replace(
    V1_DESCRIPTOR,
    name="自定义 d100（新版）",
    version="2.0",
    engine_key="custom_d100_v2",
    character_schema_version="2.0",
)

DEFAULT_MECHANICS = {
    "difficulty_tiers": {"regular": 1.0, "hard": 0.5, "extreme": 0.2},
    "partial_success": False,
}


class CustomD100V2(CustomD100V1):
    descriptor = V2_DESCRIPTOR

    def resolve_check(
        self, request: CheckRequest, actor: dict[str, Any], rng: DiceRng
    ) -> CheckResult:
        if request.kind not in {"skill", "attribute", "custom"}:
            return super().resolve_check(request, actor, rng)

        mechanics = (request.extra or {}).get("mechanics") or DEFAULT_MECHANICS
        tiers = mechanics.get("difficulty_tiers") or {}
        try:
            tier = float(tiers.get(request.difficulty, 1.0))
        except (TypeError, ValueError):
            tier = 1.0

        skill = request.target_key or DEFAULT_SKILL
        base = int((actor.get("skills") or {}).get(skill, DEFAULT_SKILL_TARGET))
        target = max(1, round(base * tier))
        dc = request.dc if request.dc is not None else DEFAULT_DC
        roll = rng.d100()
        success = roll <= target and roll <= dc
        detail = (
            f"{skill} 检定（v2/{request.difficulty}，×{tier:g}）："
            f"掷出 {roll} ≤ {target}（DC {dc}），"
            f"{'成功' if success else '失败'}"
        )
        if roll == 1:
            degree = "critical"
        elif roll == 100:
            degree = "fumble"
        elif success:
            degree = "success"
        else:
            degree = "failure"
        return CheckResult(
            success=success,
            degree=degree,
            rolls=(roll,),
            total=roll,
            target=target,
            detail=detail,
            payload={
                "kind": request.kind,
                "skill": skill,
                "roll": roll,
                "target": target,
                "dc": dc,
                "difficulty": request.difficulty,
                "tier": tier,
                "success": success,
                "detail": detail,
                "ruleset_version": "2.0",
            },
        )

    def prompt_fragment(
        self,
        *,
        module: Any = None,
        scene: dict[str, Any] | None = None,
        state: dict[str, Any] | None = None,
        mode: str = "",
    ) -> str:
        return (
            "当前使用自定义 d100 v2 规则：检定掷 1d100，目标值按难度档位缩放，"
            "再与技能值和 DC 比较。\n"
            "难度档位由内容包 mechanics 提供（regular/hard/extreme）；"
            "HP/理智等状态变化必须通过工具执行。\n"
            "v1 与 v2 的房间相互隔离；叙事不能修改房间锁定的规则版本。"
        )
