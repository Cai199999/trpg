"""规则集作用域的工具网关。

- 工具白名单与参数 schema 由当前规则引擎提供；
- 通用工具（掷骰、地图、节点）在这里实现；
- 规则相关工具通过 handler_key 调用引擎的 resolve_check / apply_effects；
- 所有状态变更写事件，事件带房间锁定的规则版本。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from jsonschema import ValidationError, validate
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.content import ContentPack
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import CheckRequest, Effect
from app.infrastructure.db.models import Room, RoomCharacter, RoomMember, Scene, utcnow
from app.infrastructure.db.repository import GameRepository
from app.rulesets.custom_d100.common import active_sheet


@dataclass
class GameContext:
    session: Session
    room: Room
    member: RoomMember
    room_character: RoomCharacter
    scene: Scene
    run_sheet: dict
    ruleset: RuleSet
    pack: ContentPack | None = None


class ToolRegistry:
    """所有地图、角色、节点变更的唯一入口；agent 只能调用这里的工具。"""

    def __init__(self, repo: GameRepository) -> None:
        self.repo = repo

    def execute(
        self, ctx: GameContext, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        specs = {spec.name: spec for spec in ctx.ruleset.tool_specs(pack=ctx.pack)}
        spec = specs.get(tool)
        if spec is None:
            return {"ok": False, "error": f"当前规则不允许工具：{tool}"}
        try:
            validate(instance=args, schema=spec.parameters)
        except ValidationError as exc:
            return {"ok": False, "error": f"工具参数非法：{exc.message}"}

        handler = getattr(self, f"_handle_{spec.handler_key}", None)
        if handler is None:
            return {"ok": False, "error": f"未实现工具处理器：{spec.handler_key}"}
        try:
            return {"ok": True, "result": handler(ctx, args)}
        except Exception as exc:  # 工具失败返回结构化错误，不改状态
            return {"ok": False, "error": str(exc)}

    # ---- 通用工具 ----

    def _handle_roll_dice(self, ctx: GameContext, args: dict) -> dict:
        result = DiceRng(settings.dice_seed).roll(str(args.get("expr", "1d100")))
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "dice.rolled",
            "system",
            "table",
            "ai",
            None,
            {
                "expr": result.expr,
                "rolls": list(result.rolls),
                "modifier": result.modifier,
                "total": result.total,
            },
        )
        return {
            "expr": result.expr,
            "rolls": list(result.rolls),
            "modifier": result.modifier,
            "total": result.total,
        }

    def _handle_check(self, ctx: GameContext, args: dict) -> dict:
        extra = dict(args.get("extra") or {})
        for key in (
            "success_loss",
            "failure_loss",
            "opponent_target",
            "damage",
            "ac",
            "slot_level",
            "ability",
        ):
            if key in args:
                extra.setdefault(key, args[key])
        # 自定义 v2 等配置驱动规则可从内容包读取难度档位等机制参数。
        if ctx.pack is not None and ctx.pack.mechanics:
            extra.setdefault("mechanics", ctx.pack.mechanics)
        request = CheckRequest(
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
        sheet = active_sheet(ctx.room_character)
        result = ctx.ruleset.resolve_check(request, sheet, DiceRng(settings.dice_seed))
        payload = dict(result.payload)
        payload.setdefault("detail", result.detail)
        payload.setdefault("success", result.success)
        payload.setdefault("degree", result.degree)

        # 检定自带的效果（如理智损失）在这里落地，并写 state.changed 事件。
        if result.effects:
            effect_result = ctx.ruleset.apply_effects(sheet, result.effects)
            if effect_result.applied:
                self.repo.update_character(
                    ctx.session, ctx.room_character, effect_result.actor
                )
                applied_payload = []
                for effect in effect_result.applied:
                    before = effect.meta.get("before", 0)
                    after = effect.meta.get("after", 0)
                    applied_payload.append(
                        {
                            "field": effect.target,
                            "before": before,
                            "after": after,
                        }
                    )
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "state.changed",
                        "table",
                        "table",
                        "system",
                        None,
                        {
                            "field": effect.target,
                            "before": before,
                            "after": after,
                            "reason": "check_effect",
                        },
                    )
                payload["effects"] = applied_payload

        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.resolved",
            "table",
            "table",
            "system",
            None,
            payload,
        )
        return payload

    def _handle_effect(self, ctx: GameContext, args: dict) -> dict:
        field = str(args.get("field") or args.get("target") or "hp")
        value = int(args.get("delta", args.get("value", 0)))
        kind = str(args.get("effect_kind", "delta"))
        result = ctx.ruleset.apply_effects(
            active_sheet(ctx.room_character),
            [Effect(kind=kind, target=field, value=value)],
        )
        if result.rejected:
            raise ValueError(result.rejected[0].get("reason", "效果被拒绝"))
        self.repo.update_character(ctx.session, ctx.room_character, result.actor)
        for effect in result.applied:
            before = effect.meta.get("before", 0)
            after = effect.meta.get("after", 0)
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "ai",
                None,
                {
                    "field": effect.target,
                    "before": before,
                    "after": after,
                    "reason": "tool",
                },
            )
        return {
            "applied": [
                {
                    "field": effect.target,
                    "before": effect.meta.get("before"),
                    "after": effect.meta.get("after"),
                }
                for effect in result.applied
            ]
        }

    def _handle_condition(self, ctx: GameContext, args: dict) -> dict:
        condition = str(args.get("condition", "")).strip()
        if not condition:
            raise ValueError("缺少状态名")
        add = bool(args.get("add", True))
        sheet = active_sheet(ctx.room_character)
        conditions = list(sheet.get("conditions") or [])
        before = list(conditions)
        if add and condition not in conditions:
            conditions.append(condition)
        elif not add and condition in conditions:
            conditions.remove(condition)
        sheet["conditions"] = conditions
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "state.changed",
            "table",
            "table",
            "ai",
            None,
            {
                "field": "conditions",
                "before": before,
                "after": conditions,
                "reason": "tool",
            },
        )
        return {"conditions": conditions}

    def _handle_rest(self, ctx: GameContext, args: dict) -> dict:
        rest_type = str(args.get("rest_type", "long_rest"))
        if rest_type not in {"short_rest", "long_rest"}:
            raise ValueError(f"不支持的休息类型：{rest_type}")
        sheet = active_sheet(ctx.room_character)
        result = ctx.ruleset.apply_effects(
            sheet, [Effect(kind=rest_type, target="rest", value=0)]
        )
        if result.rejected:
            raise ValueError(result.rejected[0].get("reason", "休息失败"))
        self.repo.update_character(ctx.session, ctx.room_character, result.actor)
        for effect in result.applied:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "ai",
                None,
                {
                    "field": "rest",
                    "before": effect.meta.get("before", 0),
                    "after": effect.meta.get("after", 0),
                    "reason": rest_type,
                },
            )
        return {"rest_type": rest_type}

    def _handle_move_token(self, ctx: GameContext, args: dict) -> dict:
        token_id = str(args.get("token_id", "player"))
        to = str(args.get("to", ""))
        scene_json = dict(ctx.scene.scene_json)
        token = next(
            (item for item in scene_json.get("tokens", []) if item["id"] == token_id),
            None,
        )
        if token is None:
            raise ValueError(f"token 不存在：{token_id}")
        if not to:
            raise ValueError("缺少目标位置")
        before = token.get("position")
        token["position"] = to
        token["visible"] = True
        revealed = False
        revealed_zone = None
        for zone in scene_json.get("zones", []):
            if zone["id"] == to:
                revealed = not bool(zone.get("visible", True))
                zone["visible"] = True
                revealed_zone = zone.get("name", to)
        self.repo.update_scene(ctx.session, ctx.scene, scene_json)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "map.token_moved",
            "table",
            "table",
            "ai",
            None,
            {"token_id": token_id, "from": before, "to": to},
        )
        if revealed:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "memory.highlight",
                "system",
                "dm",
                "system",
                None,
                {
                    "kind": "scene_reveal",
                    "zone_id": to,
                    "title": revealed_zone,
                    "text": f"场景揭示：{revealed_zone}",
                },
            )
        return {"token_id": token_id, "from": before, "to": to}

    def _handle_resolve_node(self, ctx: GameContext, args: dict) -> dict:
        node_id = str(args.get("node_id", ""))
        state = dict(ctx.room.state_json)
        nodes = ctx.run_sheet.get("key_nodes", [])
        node = next((item for item in nodes if item["id"] == node_id), None)
        if node is None:
            raise ValueError(f"节点不存在：{node_id}")
        resolved = list(state.get("resolved_nodes", []))
        if node_id not in resolved:
            resolved.append(node_id)
        state["resolved_nodes"] = resolved
        for clue in ctx.run_sheet.get("clues", []):
            if clue.get("node_id") == node_id and clue["id"] not in state.get(
                "clues", []
            ):
                state.setdefault("clues", []).append(clue["id"])
        next_node = None
        for link in node.get("links", []):
            if link.get("condition") == f"{node_id}_resolved":
                next_node = link.get("to")
                break
        if next_node:
            state["current_node_id"] = next_node
        else:
            endings = ctx.run_sheet.get("endings", [])
            if endings:
                state["ending"] = endings[0]["summary"]
                ctx.room.status = "ended"
                ctx.room.ended_at = utcnow()
        self.repo.update_state(ctx.session, ctx.room, state)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "node.resolved",
            "dm",
            "dm",
            "ai",
            None,
            {
                "node_id": node_id,
                "next": next_node,
                "outcome": args.get("outcome", "success"),
            },
            canon=True,
        )
        clue_ids = [
            clue["id"]
            for clue in ctx.run_sheet.get("clues", [])
            if clue.get("node_id") == node_id
        ]
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "memory.highlight",
            "system",
            "dm",
            "system",
            None,
            {
                "kind": "key_node",
                "node_id": node_id,
                "title": node.get("title", node_id),
                "clue_ids": clue_ids,
                "text": f"关键节点解决：{node.get('title', node_id)}",
            },
        )
        return {
            "node_id": node_id,
            "next": next_node,
            "ending": state.get("ending"),
            "resolved": resolved,
        }
