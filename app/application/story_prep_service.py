"""故事生成侧的筹备助手（支持真实 LLM；mock/失败时显式回退确定性摘要）。

输出故事梗概、细节、可能节点，并接收主持人的修改意见；
属于故事生成 Agent 侧能力，不参与开局后的对局主持。
确认后由主持人发布房间。
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.domain.errors import GameError
from app.domain.room_state import should_skip_story_prep, story_prep_enabled
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.play_mode import (
    play_mode_label,
    room_play_mode,
    story_prep_guidance,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class StoryPrepService:
    def __init__(self, repo: GameRepository | None = None, llm: Any = None) -> None:
        self.repo = repo or GameRepository()
        self.llm = llm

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
        play_mode = room_play_mode(room)
        return {
            "title": run_sheet.get("title") or room.title,
            "synopsis": run_sheet.get("premise", ""),
            "opening": run_sheet.get("opening", ""),
            "play_mode": play_mode,
            "play_mode_label": play_mode_label(play_mode),
            "details": {
                "npcs": npcs,
                "clues": [clue.get("text", "") for clue in run_sheet.get("clues", [])],
            },
            "nodes": nodes,
            "notes": [],
        }

    def _deterministic_reply(
        self, brief: dict[str, Any], user_messages: list[str]
    ) -> str:
        if user_messages:
            return (
                f"已记录你的修改：{user_messages[-1]}\n"
                f"当前方向仍是：{brief['synopsis']}\n"
                "你可以继续补充细节，确认无误后点击“确定并发布房间”。"
            )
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
        return "\n".join(lines)

    def chat(
        self,
        room: Room,
        profile_id: int,
        messages: list[dict[str, Any]],
        *,
        llm: Any = None,
    ) -> dict[str, Any]:
        if room.host_profile_id != profile_id:
            raise GameError(
                "NOT_HOST",
                f"只有房主 {master_label_for_ruleset(room.ruleset_id)} 可以筹备故事",
                403,
            )
        if not room.dm_mode:
            raise GameError("NOT_GM_ROOM", "这个房间不是主持人模式", 409)
        story_source = getattr(room, "story_source", None) or (
            (room.state_json or {}).get("story_source") if isinstance(room.state_json, dict) else None
        )
        if not story_prep_enabled(story_source, bool(room.dm_mode)):
            raise GameError(
                "STORY_PREP_DISABLED",
                "预设故事由房主主持时不走故事筹备阶段",
                409,
            )
        brief = self.brief(room)
        user_messages = [
            str(message.get("content") or "").strip()
            for message in messages
            if message.get("role") == "user"
            and str(message.get("content") or "").strip()
        ]
        if user_messages:
            brief["notes"] = list(brief.get("notes") or []) + [user_messages[-1]]
        client = llm or self.llm
        use_llm = bool(
            client is not None
            and settings.story_prep_llm_enabled
            and settings.llm_provider != "mock"
        )
        if use_llm:
            play_mode = room_play_mode(room)
            context = {
                "phase": "story_prep",
                "mode": "story_prep",
                "title": brief.get("title", ""),
                "play_mode": play_mode,
                "story_prep": {
                    "brief": brief,
                    "play_mode": play_mode,
                    "play_mode_guidance": story_prep_guidance(play_mode),
                    "history": list(messages[-12:]),
                    "latest_user_message": user_messages[-1] if user_messages else "",
                },
            }
            try:
                result = client.respond(context)
                reply = str(getattr(result, "narration", "") or "").strip()
                if reply:
                    return {
                        "reply": reply,
                        "brief": brief,
                        "source": "llm_story_prep",
                        "usage": getattr(result, "usage", None),
                    }
                error = "LLM 返回空内容"
            except Exception as exc:  # noqa: BLE001 - 筹备失败显式降级
                error = str(exc)[:300]
            return {
                "reply": self._deterministic_reply(brief, user_messages),
                "brief": brief,
                "source": "story_prep_fallback",
                "llm_error": error,
            }
        return {
            "reply": self._deterministic_reply(brief, user_messages),
            "brief": brief,
            "source": "deterministic",
        }

    def generate_character(
        self, room: Room, profile_id: int, *, prompt: str = ""
    ) -> dict[str, Any]:
        """故事筹备 Agent 按需调用角色 Agent 生成候选角色（故事 + 暗线）。"""
        from app.application.prep_character_service import PrepCharacterService

        return PrepCharacterService(self.repo).generate(
            room.id, profile_id, prompt=prompt
        )
