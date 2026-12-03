from dataclasses import asdict

from sqlalchemy.orm import Session

from app.application.context_service import ContextService
from app.application.memory_service import MemoryService
from app.application.retrieval_service import RetrievalService
from app.application.ruleset_registry import RuleSetRegistry
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.rulesets.base import RuleSet
from app.domain.views import SessionView
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMClient
from app.rulesets.custom_d100.common import active_sheet
from app.rulesets.factory import default_registry
from app.tools.registry import GameContext, ToolRegistry


class GameService:
    """用例层：编排房间、Agent、工具和事件；不写 SQL。"""

    def __init__(
        self,
        repo: GameRepository | None = None,
        llm: LLMClient | None = None,
        tools: ToolRegistry | None = None,
        context_service: ContextService | None = None,
        memory_service: MemoryService | None = None,
        retrieval_service: RetrievalService | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        if llm is None:
            from app.infrastructure.llm.factory import get_llm_client

            llm = get_llm_client()
        self.llm = llm
        self.tools = tools or ToolRegistry(self.repo)
        self.retrieval_service = retrieval_service or RetrievalService(self.repo)
        self.context_service = context_service or ContextService(
            self.repo, retrieval_service=self.retrieval_service
        )
        self.memory_service = memory_service or MemoryService(self.repo)
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()

    def create_session(self) -> SessionView:
        with db_session() as session:
            room = self.repo.create_demo_session(session)
            return self._build_view(session, room)

    def get_session(self, session_id: int) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self._build_view(session, room)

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
                ruleset, pack = self._resolve_room_ruleset(session, room)
                result = self.llm.respond(
                    self.context_service.build(
                        session, room, "start", "", ruleset=ruleset, pack=pack
                    )
                )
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
            return self._build_view(session, room)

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
            ruleset, pack = self._resolve_room_ruleset(session, room)
            result = self.llm.respond(
                self.context_service.build(
                    session, room, "action", text, ruleset=ruleset, pack=pack
                )
            )
            ctx = self._tool_context(session, room, member, ruleset, pack)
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
            self.memory_service.maybe_summarize(session, room)
            return self._build_view(session, room)

    def recall(self, session_id: int, query: str) -> dict:
        """玩家视角的过去对话检索；不返回 DM 频道与秘密事件。"""
        query = query.strip()
        if not query:
            raise GameError("EMPTY_QUERY", "检索内容不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.retrieval_service.retrieve(session, room, query, scope="player")

    def get_events(self, session_id: int) -> list[dict]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.repo.list_events(session, room.id)

    def _require_room(self, session: Session, session_id: int) -> Room:
        room = self.repo.get_room(session, session_id)
        if room is None:
            raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
        return room

    def _tool_context(
        self,
        session: Session,
        room: Room,
        member,
        ruleset: RuleSet,
        pack: ContentPack | None,
    ) -> GameContext:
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
            ruleset=ruleset,
            pack=pack,
        )

    def _resolve_room_ruleset(
        self, session: Session, room: Room
    ) -> tuple[RuleSet, ContentPack | None]:
        """按房间锁定的规则版本解析引擎与内容包；旧房间走别名。"""
        ruleset_id = room.ruleset_id or "d100_core"
        version = room.ruleset_version or "0.1.0"
        ruleset = self.ruleset_registry.resolve(ruleset_id, version)
        pack: ContentPack | None = None
        if room.content_pack_id:
            try:
                pack = self.content_loader.get(
                    room.content_pack_id, room.content_pack_version
                )
            except GameError:
                pack = None
        return ruleset, pack

    def _build_view(self, session: Session, room: Room) -> SessionView:
        ruleset, pack = self._resolve_room_ruleset(session, room)
        room_character = self.repo.get_room_character(session, room.id)
        sheet = active_sheet(room_character)
        state = dict(room.state_json or {})
        panel = ruleset.build_panel(sheet, state=state, viewer="player")
        run_sheet = room.run_sheet_json or {}
        module_id = room.module_id or run_sheet.get("id")
        module_data = (
            pack.module(module_id)
            if pack is not None and module_id in pack.modules
            else None
        )
        ruleset_info = {
            "id": ruleset.descriptor.id,
            "version": room.ruleset_version or ruleset.descriptor.version,
            "engine_key": ruleset.descriptor.engine_key,
            "name": ruleset.descriptor.name,
            "character_schema_version": ruleset.descriptor.character_schema_version,
            "license": {
                "name": ruleset.descriptor.license_name,
                "url": ruleset.descriptor.license_url,
                "attribution": ruleset.descriptor.attribution,
            },
        }
        module_info = {
            "id": module_id,
            "content_pack_id": room.content_pack_id,
            "content_pack_version": room.content_pack_version,
            "title": module_data.title if module_data else room.title,
        }
        return self.repo.build_view(
            session,
            room,
            ruleset_info=ruleset_info,
            module_info=module_info,
            character_panel=asdict(panel),
        )
