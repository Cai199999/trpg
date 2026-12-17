"""GM 建房前的故事筹备 Agent（P0 确定性版）。

输出故事梗概、细节、可能节点，并接收 GM 的修改意见；
确认后由 GM 发布房间。
"""

from __future__ import annotations

from typing import Any

from app.domain.errors import GameError
from app.domain.mode_labels import master_label_for_ruleset
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class StoryPrepService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def brief(self, room: Room) -> dict[str, Any]:
        run_sheet = room.run_sheet_json or {}
        nodes = [
            {
                "title": node.get("title", node.get("id", "")),
                "scene_id": node.get("scene_id", ""),
                "guidance": (node.get("guidance") or {}).get("standard", ""),
            }
            for node in run_sheet.get("key_nodes", [])
            if str(node.get("kind") or "") != "recovery"
        ]
        npcs = [
            {
                "name": npc.get("name", ""),
                "role": npc.get("role", ""),
                "goal": npc.get("goal", ""),
            }
            for npc in run_sheet.get("npcs", [])
        ]
        return {
            "title": run_sheet.get("title") or room.title,
            "synopsis": run_sheet.get("premise", ""),
            "opening": run_sheet.get("opening", ""),
            "details": {
                "npcs": npcs,
                "clues": [clue.get("text", "") for clue in run_sheet.get("clues", [])],
            },
            "nodes": nodes,
            "notes": [],
        }

    def chat(
        self,
        room: Room,
        profile_id: int,
        messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if room.host_profile_id != profile_id:
            raise GameError(
                "NOT_HOST",
                f"只有房主 {master_label_for_ruleset(room.ruleset_id)} 可以筹备故事",
                403,
            )
        if not room.dm_mode:
            raise GameError("NOT_GM_ROOM", "这个房间不是主持人模式", 409)
        brief = self.brief(room)
        user_messages = [
            str(message.get("content") or "").strip()
            for message in messages
            if message.get("role") == "user"
            and str(message.get("content") or "").strip()
        ]
        if user_messages:
            brief["notes"] = list(brief.get("notes") or []) + [user_messages[-1]]
        if user_messages:
            # 后续轮次只回应本次修改，不重复整份初始梗概。
            return {
                "reply": (
                    f"已记录你的修改：{user_messages[-1]}\n"
                    f"当前方向仍是：{brief['synopsis']}\n"
                    "你可以继续补充细节，确认无误后点击“确定并发布房间”。"
                ),
                "brief": brief,
            }
        lines = [
            f"《{brief['title']}》",
            f"梗概：{brief['synopsis']}",
            f"开场：{brief['opening']}",
            "可能节点：" + " → ".join(node["title"] for node in brief["nodes"]),
            "NPC："
            + "、".join(
                f"{npc['name']}（{npc['role']}）" for npc in brief["details"]["npcs"]
            ),
            "你可以修改梗概、增删节点或调整 NPC；确认后点击发布。",
        ]
        return {"reply": "\n".join(lines), "brief": brief}
