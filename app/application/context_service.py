from typing import Any

from sqlalchemy.orm import Session

from app.application.retrieval_service import RetrievalService
from app.config import settings
from app.domain.views import MessageView
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class ContextService:
    """按层组装 GM 上下文：世界层、状态层、情节层、检索层、场景层。

    MVP 只服务 AI GM（玩家频道）。后续可加 player/dm 视图过滤。
    """

    def __init__(
        self,
        repo: GameRepository,
        recent_limit: int | None = None,
        char_budget: int | None = None,
        retrieval_service: RetrievalService | None = None,
    ) -> None:
        self.repo = repo
        self.recent_limit = recent_limit or settings.context_recent_messages
        self.char_budget = char_budget or settings.context_message_budget
        self.retrieval_service = retrieval_service or RetrievalService(repo)

    def build(
        self, session: Session, room: Room, mode: str, action: str
    ) -> dict[str, Any]:
        all_messages = self.repo.list_messages(session, room.id)
        recent = all_messages[-self.recent_limit :]
        messages, message_meta = self._fit_messages(recent)

        room_character = self.repo.get_room_character(session, room.id)
        scene = self.repo.get_scene(session, room.id)
        summaries = self.repo.list_memory_summaries(session, room.id, limit=2)
        highlights = self.repo.list_memory_highlights(
            session, room.id, limit=settings.memory_highlight_limit
        )
        state = dict(room.state_json or {})
        run_sheet = room.run_sheet_json or {}
        current_node = self._current_node(run_sheet, state)
        resolved = list(state.get("resolved_nodes", []))
        all_node_ids = [node["id"] for node in run_sheet.get("key_nodes", [])]
        discovered_clues = [
            clue
            for clue in run_sheet.get("clues", [])
            if clue.get("id") in state.get("clues", [])
        ]

        # 检索层：正常行动检索相关过去事件；指代查询额外回看最近对话。
        # AI GM 可读全房间情节事件，但 DM 秘密不在这里展开（只给事件文本）。
        retrieval = self.retrieval_service.retrieve(
            session,
            room,
            action,
            scope="gm",
            exclude_seq=room.last_event_seq if mode == "action" else None,
        )

        world = {
            "title": room.title,
            "premise": run_sheet.get("premise", ""),
            "opening": run_sheet.get("opening", ""),
            "difficulty": room.difficulty,
            "current_node": current_node,
            "resolved_node_ids": resolved,
            "unresolved_node_ids": [
                node_id for node_id in all_node_ids if node_id not in resolved
            ],
            "npcs": [
                {
                    "id": npc.get("id"),
                    "name": npc.get("name"),
                    "role": npc.get("role"),
                    "knowledge": npc.get("knowledge", []),
                    "secret": npc.get("secret", ""),
                }
                for npc in run_sheet.get("npcs", [])
            ],
            "discovered_clues": discovered_clues,
        }

        return {
            "mode": mode,
            "action": action,
            "title": room.title,
            "difficulty": room.difficulty,
            # 保留 run_sheet 兼容 Mock 与现有适配器；后续可只传 world 层。
            "run_sheet": run_sheet,
            "world": world,
            "state": state,
            "character": room_character.snapshot_json if room_character else {},
            "scene": scene.scene_json if scene else {},
            "messages": messages,
            # 检索层：给模型的过去事件证据，与最近对话、摘要互补。
            "retrieval": retrieval,
            "memory": {"summaries": summaries, "highlights": highlights},
            "context_meta": {
                **message_meta,
                "summary_count": len(summaries),
                "highlight_count": len(highlights),
                "retrieved_count": retrieval["count"],
                "retrieval_is_reference": retrieval["is_reference"],
            },
        }

    def _current_node(self, run_sheet: dict, state: dict) -> dict | None:
        current_id = state.get("current_node_id")
        for node in run_sheet.get("key_nodes", []):
            if node.get("id") == current_id:
                return {
                    "id": node.get("id"),
                    "title": node.get("title"),
                    "scene_id": node.get("scene_id"),
                    "recommended_capabilities": node.get(
                        "recommended_capabilities", []
                    ),
                    "links": node.get("links", []),
                    "guidance": node.get("guidance", {}),
                }
        return None

    def _fit_messages(self, messages: list[MessageView]) -> tuple[list[dict], dict]:
        """从最新消息往前装，超出字符预算就截断；保留时间顺序。"""
        included: list[dict[str, str]] = []
        used = 0
        truncated = False
        for message in reversed(messages):
            cost = len(message.role) + len(message.text) + 4
            if used + cost <= self.char_budget:
                included.append({"role": message.role, "text": message.text})
                used += cost
                continue
            remaining = self.char_budget - used - 4
            if remaining > 20:
                included.append(
                    {"role": message.role, "text": message.text[:remaining] + "…"}
                )
                used += remaining + 4
            truncated = True
            break
        included.reverse()
        return included, {
            "recent_limit": self.recent_limit,
            "message_budget_chars": self.char_budget,
            "included_messages": len(included),
            "used_chars": used,
            "truncated": truncated,
        }
