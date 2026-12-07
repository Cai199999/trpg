"""独立检定层：把“工具参数 → CheckRequest → 引擎判定 → 效果落地”收在一处。

工具网关只负责持久化与事件；规则引擎只负责机制。
这一层不写数据库，方便单测与后续多种工具复用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.domain.content import ContentPack
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import (
    CheckRequest,
    CheckResult,
    EffectResult,
)
from app.domain.rulesets.states import state_from_result

# 工具参数中需要透传给引擎的额外字段。
_EXTRA_KEYS = (
    "success_loss",
    "failure_loss",
    "opponent_target",
    "damage",
    "ac",
    "slot_level",
    "ability",
    "intent",
)


@dataclass(frozen=True)
class CheckOutcome:
    request: CheckRequest
    result: CheckResult
    effect_result: EffectResult | None = None

    def to_payload(self) -> dict[str, Any]:
        payload = dict(self.result.payload)
        payload.setdefault("detail", self.result.detail)
        payload.setdefault("success", self.result.success)
        payload.setdefault("degree", self.result.degree)
        # AI 只消费四态：大失败 / 失败 / 成功 / 大成功。
        payload.setdefault(
            "state", state_from_result(self.result.degree, self.result.success)
        )
        if self.effect_result and self.effect_result.applied:
            payload["effects"] = [
                {
                    "field": effect.target,
                    "before": effect.meta.get("before"),
                    "after": effect.meta.get("after"),
                }
                for effect in self.effect_result.applied
            ]
        return payload


class CheckService:
    """一次检定的应用层入口。"""

    def __init__(
        self,
        ruleset: RuleSet,
        pack: ContentPack | None = None,
        seed: int | None = None,
    ) -> None:
        self.ruleset = ruleset
        self.pack = pack
        self.seed = settings.dice_seed if seed is None else seed

    def build_request(self, args: dict[str, Any]) -> CheckRequest:
        extra = dict(args.get("extra") or {})
        for key in _EXTRA_KEYS:
            if key in args:
                extra.setdefault(key, args[key])
        # 配置驱动规则（如自定义 v2）可从内容包读取难度档位。
        if self.pack is not None and self.pack.mechanics:
            extra.setdefault("mechanics", self.pack.mechanics)
        return CheckRequest(
            kind=str(args.get("kind", "skill")),
            target_key=str(
                args.get("skill")
                or args.get("target_key")
                or args.get("attack")
                or args.get("spell")
                or args.get("ability")
                or ""
            ),
            difficulty=str(args.get("difficulty", "regular")),
            dc=int(args["dc"]) if args.get("dc") is not None else None,
            advantage=str(args.get("advantage", "normal")),
            bonus_dice=int(args.get("bonus_dice", 0)),
            penalty_dice=int(args.get("penalty_dice", 0)),
            extra=extra,
        )

    def resolve(self, actor: dict[str, Any], args: dict[str, Any]) -> CheckOutcome:
        request = self.build_request(args)
        result = self.ruleset.resolve_check(request, actor, DiceRng(self.seed))
        effect_result = None
        if result.effects:
            effect_result = self.ruleset.apply_effects(actor, result.effects)
        return CheckOutcome(request=request, result=result, effect_result=effect_result)
