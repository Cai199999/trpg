from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.infrastructure.db.models import Room, RoomCharacter, RoomMember, Scene, utcnow
from app.infrastructure.db.repository import GameRepository
from app.tools.dice import check_d100, roll_dice


@dataclass
class GameContext:
    session: Session
    room: Room
    member: RoomMember
    room_character: RoomCharacter
    scene: Scene
    run_sheet: dict


class ToolRegistry:
    """所有地图、角色、节点变更的唯一入口；agent 只能调用这里的工具。"""

    def __init__(self, repo: GameRepository) -> None:
        self.repo = repo

    def execute(
        self, ctx: GameContext, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        handler = getattr(self, f"_tool_{tool}", None)
        if handler is None:
            return {"ok": False, "error": f"未知工具：{tool}"}
        try:
            return {"ok": True, "result": handler(ctx, args)}
        except Exception as exc:  # 工具失败返回结构化错误，不改状态
            return {"ok": False, "error": str(exc)}

    def _tool_roll_dice(self, ctx: GameContext, args: dict) -> dict:
        result = roll_dice(str(args.get("expr", "1d100")), seed=settings.dice_seed)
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
                "rolls": result.rolls,
                "modifier": result.modifier,
                "total": result.total,
            },
        )
        return {
            "expr": result.expr,
            "rolls": result.rolls,
            "modifier": result.modifier,
            "total": result.total,
        }

    def _tool_check_skill(self, ctx: GameContext, args: dict) -> dict:
        skill = str(args.get("skill", "investigation"))
        sheet = ctx.room_character.snapshot_json
        target = int(sheet.get("skills", {}).get(skill, 30))
        dc = int(args.get("dc", 50))
        roll, success = check_d100(target, dc, seed=settings.dice_seed)
        detail = f"{skill} 检定：掷出 {roll} ≤ {target}（DC {dc}），{'成功' if success else '失败'}"
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.resolved",
            "table",
            "table",
            "system",
            None,
            {
                "skill": skill,
                "roll": roll,
                "target": target,
                "dc": dc,
                "success": success,
                "detail": detail,
            },
        )
        return {
            "skill": skill,
            "roll": roll,
            "target": target,
            "dc": dc,
            "success": success,
            "detail": detail,
        }

    def _tool_move_token(self, ctx: GameContext, args: dict) -> dict:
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

    def _tool_update_character(self, ctx: GameContext, args: dict) -> dict:
        field = str(args.get("field", ""))
        delta = int(args.get("delta", 0))
        if field not in {"hp", "sanity"}:
            raise ValueError(f"不支持的字段：{field}")
        sheet = dict(ctx.room_character.snapshot_json)
        before = int(sheet.get(field, 0))
        after = max(0, before + delta)
        sheet[field] = after
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "state.changed",
            "table",
            "table",
            "ai",
            None,
            {"field": field, "before": before, "after": after, "reason": "tool"},
        )
        return {"field": field, "before": before, "after": after}

    def _tool_resolve_node(self, ctx: GameContext, args: dict) -> dict:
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
