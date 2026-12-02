from typing import Any

from sqlalchemy.orm import Session

from app.domain.errors import GameError
from app.domain.views import SessionView
from app.infrastructure.db.models import Room, RoomCharacter, Scene, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMClient
from app.tools.registry import GameContext, ToolRegistry


class GameService:
    """用例层：编排房间、Agent、工具和事件；不写 SQL。"""

    def __init__(
        self,
        repo: GameRepository | None = None,
        llm: LLMClient | None = None,
        tools: ToolRegistry | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        if llm is None:
            from app.infrastructure.llm.factory import get_llm_client

            llm = get_llm_client()
        self.llm = llm
        self.tools = tools or ToolRegistry(self.repo)

    def create_session(self) -> SessionView:
        with db_session() as session:
            room = self.repo.create_demo_session(session)
            return self.repo.build_view(session, room)

    def get_session(self, session_id: int) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.repo.build_view(session, room)

    def start(self, session_id: int) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status == "ended":
                raise GameError("ROOM_ENDED", "这局已经结束", 409)
            if room.status == "lobby":
                room.status = "playing"
                room.started_at = utcnow()
                self.repo.append_event(
                    session,
                    room,
                    "session.started",
                    "table",
                    "table",
                    "system",
                    None,
                    {"title": room.title},
                )
                result = self.llm.respond(self._context(session, room, "start", ""))
                self.repo.append_event(
                    session,
                    room,
                    "narrative.completed",
                    "table",
                    "table",
                    "ai",
                    None,
                    {"text": result.narration},
                )
            return self.repo.build_view(session, room)

    def act(self, session_id: int, text: str) -> SessionView:
        text = text.strip()
        if not text:
            raise GameError("EMPTY_ACTION", "行动不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在游戏中", 409)
            member = self.repo.get_member(session, room.id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "找不到房间成员", 404)
            self.repo.append_event(
                session,
                room,
                "action.declared",
                "table",
                "table",
                "player",
                member.id,
                {"text": text, "member_id": member.id},
            )
            result = self.llm.respond(self._context(session, room, "action", text))
            ctx = self._tool_context(session, room, member)
            for call in result.tool_calls:
                tool = str(call.get("tool", ""))
                args = call.get("args", {}) or {}
                tool_result = self.tools.execute(ctx, tool, args)
                if not tool_result.get("ok"):
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "system",
                        "table",
                        "system",
                        None,
                        {
                            "text": f"工具 {tool} 失败：{tool_result.get('error', '未知错误')}"
                        },
                    )
            state = dict(room.state_json or {})
            state["clock_min"] = int(state.get("clock_min", 0)) + 1
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "narrative.completed",
                "table",
                "table",
                "ai",
                None,
                {"text": result.narration},
            )
            return self.repo.build_view(session, room)

    def get_events(self, session_id: int) -> list[dict]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.repo.list_events(session, room.id)

    def _require_room(self, session: Session, session_id: int) -> Room:
        room = self.repo.get_room(session, session_id)
        if room is None:
            raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
        return room

    def _tool_context(self, session: Session, room: Room, member) -> GameContext:
        room_character = self.repo.get_room_character(session, room.id)
        scene = self.repo.get_scene(session, room.id)
        if room_character is None or scene is None:
            raise GameError("ROOM_STATE_INVALID", "房间状态不完整", 409)
        return GameContext(
            session=session,
            room=room,
            member=member,
            room_character=room_character,
            scene=scene,
            run_sheet=room.run_sheet_json,
        )

    def _context(
        self, session: Session, room: Room, mode: str, action: str
    ) -> dict[str, Any]:
        messages = self.repo.list_messages(session, room.id)[-12:]
        room_character = self.repo.get_room_character(session, room.id)
        scene = self.repo.get_scene(session, room.id)
        return {
            "mode": mode,
            "action": action,
            "title": room.title,
            "run_sheet": room.run_sheet_json,
            "state": room.state_json,
            "character": room_character.snapshot_json if room_character else {},
            "scene": scene.scene_json if scene else {},
            "messages": [{"role": item.role, "text": item.text} for item in messages],
        }
