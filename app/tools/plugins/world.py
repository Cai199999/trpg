"""世界规则与角色状态工具插件（从 registry 拆出）。

P2-3 从 `app/tools/registry.py` 抽离：条件、特质、生命周期、休息、世界变化记录、
标记移动与失败代价处理，通过 Mixin 挂载到 ToolRegistry。
"""

from __future__ import annotations

import copy

from app.application.trait_service import TraitRejected
from app.domain.rulesets.models import Effect
from app.domain.story_ledgers import normalize_world_change_zone
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class WorldToolPlugin:
    plugin_id = "world"
    handler_keys = (
        "condition",
        "trait_grant",
        "trait_remove",
        "trait_expire",
        "rest",
        "record_world_change",
        "move_token",
    )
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
        # 旧数据可能在 combat.conditions 维护副本；写入时保持两处一致。
        combat = sheet.get("combat")
        if isinstance(combat, dict):
            combat["conditions"] = list(conditions)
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

    def _handle_trait_grant(self, ctx: GameContext, args: dict) -> dict:
        try:
            return self.traits.grant(
                ctx.session,
                ctx.room,
                ctx.room_character,
                args,
                ctx.ruleset,
                profile_id=ctx.member.profile_id,
                turn_id=ctx.turn_id,
                source_type=str(args.get("source_type") or "story_event"),
                source_id=str(args.get("source_id") or ""),
            )
        except TraitRejected as exc:
            raise ValueError(str(exc)) from exc

    def _handle_trait_remove(self, ctx: GameContext, args: dict) -> dict:
        trait_id = str(args.get("trait_id") or "").strip()
        if not trait_id:
            raise ValueError("缺少 trait_id")
        try:
            return self.traits.remove(
                ctx.session,
                ctx.room,
                ctx.room_character,
                trait_id,
                ctx.ruleset,
                profile_id=ctx.member.profile_id,
                turn_id=ctx.turn_id,
                reason=str(args.get("reason") or ""),
            )
        except TraitRejected as exc:
            raise ValueError(str(exc)) from exc

    def _handle_trait_expire(self, ctx: GameContext, args: dict) -> dict:
        event_id = str(args.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("缺少 event_id")
        removed = self.traits.expire_for_event(
            ctx.session,
            ctx.room,
            ctx.room_character,
            event_id,
            ctx.ruleset,
            profile_id=ctx.member.profile_id,
            turn_id=ctx.turn_id,
        )
        return {"expired": removed}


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

    def _handle_record_world_change(self, ctx: GameContext, args: dict) -> dict:
        """记录叙事中已经发生的持久世界变化；不改变规则数值。"""
        description = str(args.get("description") or "").strip()
        if not description:
            raise ValueError("description 不能为空")
        if len(description) > 300:
            raise ValueError("description 过长（最多 300 字）")
        kind = str(args.get("kind") or "environment").strip()[:32]
        zone_id = normalize_world_change_zone(
            ctx.run_sheet, str(args.get("zone_id") or "").strip()
        )[:64]
        npc_id = str(args.get("npc_id") or "").strip()[:64]
        persistent = args.get("persistent")
        if persistent is None:
            persistent = True
        state = self._scene_state(ctx)
        changes = list(state.get("world_changes") or [])
        change = {
            "kind": kind,
            "description": description,
            "zone_id": zone_id,
            "npc_id": npc_id,
            "persistent": bool(persistent),
            "world_clock_min": int(
                state.get("world_clock_min")
                if state.get("world_clock_min") is not None
                else (ctx.shared_state or {}).get("world_clock_min", 0) or 0
            ),
            "turn_id": ctx.turn_id,
        }
        changes.append(change)
        state["world_changes"] = changes[-100:]
        self._save_scene_state(ctx, state)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "world.change",
            "table",
            ctx.visibility or "table",
            "ai",
            None,
            change,
        )
        return {"change": change}

    def _handle_move_token(self, ctx: GameContext, args: dict) -> dict:
        token_id = str(args.get("token_id", "player"))
        to = str(args.get("to", ""))
        if not to:
            raise ValueError("缺少目标位置")
        if ctx.visibility and ctx.visibility != "table":
            # 单独行动只移动自己的地图位置，不改变队伍共享 token。
            if not ctx.member.profile_id:
                raise ValueError("单独行动缺少玩家档案")
            shared = dict(ctx.room.state_json or {})
            positions = dict(shared.get("solo_positions") or {})
            before = positions.get(str(ctx.member.profile_id), "")
            scenes = dict(shared.get("scene_states") or {})
            scene = dict(scenes.get(ctx.scene_id) or {})
            participants = [
                int(item) for item in (scene.get("participants") or [])
            ] or [ctx.member.profile_id]
            for participant in participants:
                positions[str(participant)] = to
            shared["solo_positions"] = positions
            if ctx.scene_id and ctx.scene_id in scenes:
                scene["scene_id"] = to
                state = dict(scene.get("state") or {})
                zones = list(state.get("visible_zones") or [])
                if to not in zones:
                    zones.append(to)
                state["visible_zones"] = zones
                scene["state"] = state
                scene_map = dict(scene.get("map") or {})
                map_zones = list(scene_map.get("zones") or [])
                for zone in map_zones:
                    if zone.get("id") == to:
                        zone["visible"] = True
                scene_map["zones"] = map_zones
                tokens = list(scene_map.get("tokens") or [])
                for token in tokens:
                    token["position"] = to
                    token["visible"] = True
                scene_map["tokens"] = tokens
                scene["map"] = scene_map
                scenes[ctx.scene_id] = scene
                shared["scene_states"] = scenes
            self.repo.update_state(ctx.session, ctx.room, shared)
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "map.solo_position",
                "dm",
                "dm",
                "system",
                None,
                {"profile_id": ctx.member.profile_id, "from": before, "to": to},
            )
            return {"token_id": token_id, "from": before, "to": to, "solo": True}
        scene_json = copy.deepcopy(ctx.scene.scene_json)
        tokens = list(scene_json.get("tokens") or [])
        token = next((item for item in tokens if item["id"] == token_id), None)
        resolved_token_id = token_id
        if token is None:
            # 模型常用 member_id / profile_id 猜 token id；统一归一到
            # 队伍聚合 token，避免“token 不存在”把整轮行动打断。
            aggregate = next(
                (item for item in tokens if item.get("id") == "player"), None
            )
            if aggregate is not None:
                token = aggregate
                resolved_token_id = "player"
            else:
                # 场景没有任何玩家 token 时补一个，保证不会因数据缺失失败。
                token = {
                    "id": "player",
                    "name": "你们",
                    "position": to or "",
                    "visible": True,
                }
                tokens.append(token)
                resolved_token_id = "player"
        if not to:
            to = str(token.get("position") or "")
        before = token.get("position")
        token["position"] = to
        token["visible"] = True
        # 队伍聚合 token 移动时，历史 AI 成员 token 也一起移动；
        # 否则它们会永远留在开局区域，地图上出现旧位置的影子。
        if resolved_token_id == "player":
            for item in tokens:
                if str(item.get("id") or "").startswith(("player_", "profile_")):
                    item["position"] = to
                    item["visible"] = True
        scene_json["tokens"] = tokens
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
            {
                "token_id": resolved_token_id,
                "requested_token_id": token_id,
                "from": before,
                "to": to,
            },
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
        return {"token_id": resolved_token_id, "from": before, "to": to}

    def _apply_failure_effects(
        self, ctx: GameContext, state: dict, effects: dict
    ) -> None:
        """失败代价：按节点配置扣规则资源或推进时钟，不阻塞剧情。"""
        if not effects:
            return
        sheet = active_sheet(ctx.room_character)
        derived = sheet.get("derived") if isinstance(sheet.get("derived"), dict) else {}
        resource_effects: dict[str, int] = {}
        for field, delta in effects.items():
            if field == "clock_min":
                try:
                    state["clock_min"] = max(
                        0, int(state.get("clock_min", 0)) + int(delta)
                    )
                except (TypeError, ValueError):
                    continue
                continue
            resource_effects[field] = delta
        if resource_effects:
            from app.domain.rulesets.spi import apply_failure_resource_effects

            sheet, applied_items = apply_failure_resource_effects(
                ctx.ruleset, sheet, resource_effects
            )
            for item in applied_items:
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "state.changed",
                    "table",
                    "table",
                    "system",
                    None,
                    {
                        "field": item.get("field"),
                        "before": int(item.get("before", 0)),
                        "after": int(item.get("after", 0)),
                        "reason": "failure_cost",
                    },
                    canon=True,
                )
            self.repo.update_character(ctx.session, ctx.room_character, sheet)

