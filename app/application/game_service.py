import re
from dataclasses import asdict
from typing import Any

from sqlalchemy.orm import Session

from app.application.context_service import ContextService
from app.application.memory_service import MemoryService
from app.application.narration_guard import NarrationGuard
from app.application.retrieval_service import RetrievalService
from app.application.ruleset_registry import RuleSetRegistry
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.room_state import assert_transition
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.states import aggregate_states
from app.domain.views import SessionView
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMClient, LLMResult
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
        self.narration_guard = NarrationGuard()
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()

    def create_session(self) -> SessionView:
        with db_session() as session:
            room = self.repo.create_demo_session(session)
            return self._build_view(session, room)

    def get_session(
        self, session_id: int, profile_id: int | None = None
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self._build_view(session, room, profile_id=profile_id)

    def start(self, session_id: int, profile_id: int | None = None) -> SessionView:
        fallback = "你们下一步做什么？"
        # 短事务：只做状态切换与事件，LLM 调用不占数据库锁。
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status == "ended":
                raise GameError("ROOM_ENDED", "这局已经结束", 409)
            if room.status == "playing":
                return self._build_view(session, room, profile_id=profile_id)
            if room.status not in {"lobby", "voting", "starting"}:
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能开局",
                    409,
                )
            self._require_host(room, profile_id)
            members = self.repo.list_members(session, room.id)
            if len(members) < room.min_players:
                raise GameError(
                    "MIN_PLAYERS",
                    f"至少需要 {room.min_players} 人才能开局",
                    409,
                )
            if any(not member.ready for member in members):
                raise GameError(
                    "READY_REQUIRED",
                    "还有玩家未准备",
                    409,
                )
            assert_transition(room.status, "playing")
            actor = self._select_member(session, room, profile_id)
            actor_character = self._member_character(session, room, actor)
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
            fallback = (room.run_sheet_json or {}).get("opening") or fallback
            start_context = self.context_service.build(
                session,
                room,
                "start",
                "",
                ruleset=ruleset,
                pack=pack,
                phase="start",
                actor_character=actor_character,
            )

        result, llm_error = self._safe_respond(start_context, fallback)

        with db_session() as session:
            room = self._require_room(session, session_id)
            guard = self.narration_guard.inspect(
                result.narration or fallback, room.run_sheet_json
            )
            self.repo.append_event(
                session,
                room,
                "narrative.completed",
                "table",
                "table",
                "ai",
                None,
                {
                    "text": guard.text.strip() or fallback,
                    "flagged": guard.issues,
                },
            )
            if guard.issues:
                self.repo.append_event(
                    session,
                    room,
                    "narration.flagged",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {"phase": "start", "issues": guard.issues},
                )
            if llm_error:
                self.repo.append_event(
                    session,
                    room,
                    "llm.fallback",
                    "system",
                    "dm",
                    "system",
                    None,
                    {"phase": "start", "reason": llm_error},
                )
            return self._build_view(session, room, profile_id=profile_id)

    def act(
        self, session_id: int, text: str, profile_id: int | None = None
    ) -> SessionView:
        text = text.strip()
        if not text:
            raise GameError("EMPTY_ACTION", "行动不能为空", 422)

        # 1) 短事务：写行动事件并组装规划上下文。
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError(
                    "ROOM_NOT_PLAYING",
                    f"房间当前状态为 {room.status}，不能行动",
                    409,
                )
            member = self._select_member(session, room, profile_id)
            actor_character = self._member_character(session, room, member)
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            self.repo.append_event(
                session,
                room,
                "action.declared",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": text,
                    "member_id": member.id,
                    "author_name": profile.display_name if profile else "玩家",
                },
            )
            ruleset, pack = self._resolve_room_ruleset(session, room)
            plan_context = self.context_service.build(
                session,
                room,
                "action",
                text,
                ruleset=ruleset,
                pack=pack,
                phase="plan",
                actor_character=actor_character,
            )

        # 2) LLM 规划工具，不占数据库事务。
        plan, plan_error = self._safe_respond(plan_context, "")

        # 3) 短事务：执行工具并落事件。
        tool_results: list[dict] = []
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_member(session, room, profile_id)
            actor_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            ctx = self._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                actor_character,
            )
            deferred_resolves: list[dict] = []
            for call in plan.tool_calls:
                tool = str(call.get("tool", ""))
                args = call.get("args", {}) or {}
                if tool == "resolve_node":
                    # 节点结算要等其他检定结果出来后再校验，避免 LLM 提前推进。
                    deferred_resolves.append(args)
                    continue
                tool_result = self.tools.execute(ctx, tool, args)
                tool_results.append(
                    {
                        "tool": tool,
                        "ok": bool(tool_result.get("ok")),
                        "result": tool_result.get("result"),
                        "error": tool_result.get("error"),
                    }
                )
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
            for args in deferred_resolves:
                node_id = str(args.get("node_id", ""))
                if not self._can_resolve_node(ctx, node_id, tool_results, text):
                    continue
                tool_result = self.tools.execute(ctx, "resolve_node", args)
                tool_results.append(
                    {
                        "tool": "resolve_node",
                        "ok": bool(tool_result.get("ok")),
                        "result": tool_result.get("result"),
                        "error": tool_result.get("error"),
                    }
                )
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
                            "text": "工具 resolve_node 失败："
                            f"{tool_result.get('error', '未知错误')}"
                        },
                    )

        check_state, check_detail = self._extract_check_state(tool_results)

        # 4) 短事务：组装叙事上下文。
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_member(session, room, profile_id)
            actor_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            narrate_context = self.context_service.build(
                session,
                room,
                "action",
                text,
                ruleset=ruleset,
                pack=pack,
                phase="narrate",
                actor_character=actor_character,
            )
            narrate_context["tool_results"] = tool_results
            narrate_context["check_state"] = check_state
            narrate_context["check_detail"] = check_detail
            narrate_context["planned_stage_id"] = plan.meta.get("stage_id")

        # 5) LLM 叙事，不占数据库事务。
        narration, narrate_error = self._safe_respond(narrate_context, "……")

        # 6) 短事务：写叙事、时钟与记忆摘要。
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_member(session, room, profile_id)
            actor_character = self._member_character(session, room, member)
            # LLM 偶尔会漏掉 resolve_node，导致节点永远停住。
            # 这里做确定性兜底：只要本轮完成了与当前节点匹配的检定/战斗，
            # 就自动结算当前节点，保证剧情能继续推进。
            self._auto_resolve_current_node(
                session,
                room,
                member,
                actor_character,
                tool_results,
                check_state,
            )
            guard = self.narration_guard.inspect(
                narration.narration.strip() or "……", room.run_sheet_json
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
                {
                    "text": guard.text.strip() or "……",
                    "check_state": check_state,
                    "check_detail": check_detail,
                    "flagged": guard.issues,
                },
            )
            if guard.issues:
                self.repo.append_event(
                    session,
                    room,
                    "narration.flagged",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {"phase": "action", "issues": guard.issues},
                )
            if plan_error or narrate_error:
                self.repo.append_event(
                    session,
                    room,
                    "llm.fallback",
                    "system",
                    "dm",
                    "system",
                    None,
                    {
                        "phase": "action",
                        "plan_error": plan_error,
                        "narrate_error": narrate_error,
                    },
                )
            self.memory_service.maybe_summarize(session, room)
            return self._build_view(session, room, profile_id=profile_id)

    def pause(self, session_id: int, profile_id: int | None = None) -> SessionView:
        return self._set_status(
            session_id, profile_id, target="paused", reason="host_pause"
        )

    def resume(self, session_id: int, profile_id: int | None = None) -> SessionView:
        return self._set_status(
            session_id, profile_id, target="playing", reason="host_resume"
        )

    def end(self, session_id: int, profile_id: int | None = None) -> SessionView:
        return self._set_status(
            session_id, profile_id, target="ended", reason="host_end"
        )

    def cancel(self, session_id: int, profile_id: int | None = None) -> SessionView:
        return self._set_status(
            session_id, profile_id, target="cancelled", reason="host_cancel"
        )

    def _set_status(
        self,
        session_id: int,
        profile_id: int | None,
        *,
        target: str,
        reason: str,
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            assert_transition(room.status, target)
            previous = room.status
            room.status = target
            if target == "ended":
                room.ended_at = utcnow()
            self.repo.append_event(
                session,
                room,
                "room.state_changed",
                "system",
                "table",
                "system",
                None,
                {"from": previous, "to": target, "reason": reason},
            )
            return self._build_view(session, room, profile_id=profile_id)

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

    def get_visible_events(
        self,
        session_id: int,
        *,
        after_seq: int = 0,
        profile_id: int | None = None,
    ) -> list[dict]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.repo.list_visible_events(
                session,
                room.id,
                after_seq=after_seq,
                profile_id=profile_id,
            )

    def reconnect(self, session_id: int, profile_id: int) -> dict:
        view = self.get_session(session_id, profile_id=profile_id)
        events = self.get_visible_events(session_id, after_seq=0, profile_id=profile_id)
        return {
            "view": asdict(view),
            "last_seq": events[-1]["seq"] if events else 0,
        }

    def _require_room(self, session: Session, session_id: int) -> Room:
        room = self.repo.get_room(session, session_id)
        if room is None:
            raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
        return room

    def _safe_respond(
        self, context: dict, fallback: str
    ) -> tuple[LLMResult, str | None]:
        """LLM 失败时降级为占位叙事，避免接口 500。"""
        try:
            return self.llm.respond(context), None
        except Exception as exc:  # 网络/配额/解析错误都不应打断房间
            return (
                LLMResult(
                    narration=fallback,
                    tool_calls=[],
                    meta={"fallback": True},
                ),
                str(exc),
            )

    def _extract_check_state(self, tool_results: list[dict]) -> tuple[str | None, str]:
        """从工具结果中提取检定四态；多检定取最坏状态作为叙事基调。"""
        states: list[str] = []
        details: list[str] = []
        for item in tool_results:
            result = item.get("result")
            if not isinstance(result, dict):
                continue
            state = result.get("state")
            if state:
                states.append(str(state))
                if result.get("detail"):
                    details.append(str(result["detail"]))
        return aggregate_states(states), "；".join(details)

    def _can_resolve_node(
        self,
        ctx: GameContext,
        node_id: str,
        tool_results: list[dict],
        action: str,
    ) -> bool:
        """校验 LLM 的 resolve_node 是否真的在处理当前节点。

        真实 LLM 容易在“打听方向”时也顺手结算当前节点，导致跳关。
        规则：
        - 只能结算当前节点；
        - 本轮有匹配当前节点的检定/战斗 → 允许；
        - 本轮有检定但不匹配 → 拒绝（说明玩家还在处理别处）；
        - 本轮没有检定 → 只有行动明确提到节点标题时才允许。
        """
        state = dict(ctx.room.state_json or {})
        if not node_id or node_id != state.get("current_node_id"):
            return False
        node = next(
            (
                item
                for item in (ctx.run_sheet or {}).get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None:
            return False
        if self._node_check_relevant(node, tool_results):
            return True
        has_check = any(
            isinstance(item.get("result"), dict) and bool(item["result"].get("state"))
            for item in tool_results
        )
        if has_check:
            return False
        return self._action_mentions_node(action, node)

    def _auto_resolve_current_node(
        self,
        session: Session,
        room: Room,
        member,
        room_character,
        tool_results: list[dict],
        check_state: str | None,
    ) -> dict | None:
        """确定性节点兜底：避免真实 LLM 漏调 resolve_node 卡住剧情。

        只有本轮确实执行了与当前节点匹配的检定/战斗才推进；
        玩家还在打听、赶路或闲聊时不会误触发。
        """
        if any(
            item.get("tool") == "resolve_node" and item.get("ok")
            for item in tool_results
        ):
            return None
        state = dict(room.state_json or {})
        node_id = state.get("current_node_id")
        if not node_id or node_id in state.get("resolved_nodes", []):
            return None
        run_sheet = room.run_sheet_json or {}
        node = next(
            (
                item
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None or not self._node_check_relevant(node, tool_results):
            return None
        scene = self.repo.get_scene(session, room.id)
        if scene is None:
            return None
        ruleset, pack = self._resolve_room_ruleset(session, room)
        ctx = GameContext(
            session=session,
            room=room,
            member=member,
            room_character=room_character,
            scene=scene,
            run_sheet=run_sheet,
            ruleset=ruleset,
            pack=pack,
        )
        return self.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": check_state or "auto",
                "auto": True,
            },
        )

    def _node_check_relevant(self, node: dict, tool_results: list[dict]) -> bool:
        """判断本轮检定是否在正面处理当前关键节点。"""
        skills: set[str] = set()
        for capability in node.get("recommended_capabilities", []) or []:
            for requirement in capability.get("any_of", []) or []:
                if requirement.get("skill"):
                    skills.add(str(requirement["skill"]))
        for item in tool_results:
            if not item.get("ok"):
                continue
            result = item.get("result")
            if not isinstance(result, dict) or not result.get("state"):
                continue
            kind = result.get("kind")
            skill = result.get("skill")
            if kind == "sanity":
                return True
            # 战斗只在终局节点作为推进条件；社交/调查节点里的攻击不推进剧情。
            if kind == "attack" and not node.get("links"):
                return True
            if skill and str(skill) in skills:
                return True
        return False

    def _action_mentions_node(self, action: str, node: dict) -> bool:
        """用节点标题片段判断玩家是否明确在描述当前节点。"""
        title = str(node.get("title") or "").strip()
        if not title:
            return False
        segments = [part for part in re.split(r"[的与和·\s]+", title) if len(part) >= 2]
        return any(segment in action for segment in (segments or [title]))

    def _tool_context(
        self,
        session: Session,
        room: Room,
        member,
        ruleset: RuleSet,
        pack: ContentPack | None,
        room_character=None,
    ) -> GameContext:
        room_character = room_character or self._member_character(session, room, member)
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

    def _select_member(
        self, session: Session, room: Room, profile_id: int | None
    ) -> Any:
        if profile_id is not None:
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            return member
        member = self.repo.get_member(session, room.id)
        if member is None:
            raise GameError("MEMBER_NOT_FOUND", "找不到房间成员", 404)
        return member

    def _member_character(self, session: Session, room: Room, member) -> Any:
        character = self.repo.get_room_character_for_member(session, room.id, member.id)
        if character is None:
            raise GameError("ROOM_STATE_INVALID", "房间角色不完整", 409)
        return character

    def _member_views(self, session: Session, room: Room) -> list[dict]:
        views: list[dict] = []
        for member in self.repo.list_members(session, room.id):
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            views.append(
                {
                    "member_id": member.id,
                    "profile_id": member.profile_id,
                    "display_name": (
                        profile.display_name
                        if profile
                        else ("AI" if member.is_ai else "玩家")
                    ),
                    "role": member.role,
                    "seat_no": member.seat_no,
                    "ready": member.ready,
                    "is_ai": member.is_ai,
                    "status": member.status,
                }
            )
        return views

    def _require_host(self, room: Room, profile_id: int | None) -> None:
        if (
            profile_id is not None
            and room.host_profile_id is not None
            and profile_id != room.host_profile_id
        ):
            raise GameError("NOT_HOST", "只有房主可以执行该操作", 403)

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

    def _build_view(
        self,
        session: Session,
        room: Room,
        profile_id: int | None = None,
    ) -> SessionView:
        ruleset, pack = self._resolve_room_ruleset(session, room)
        members = self._member_views(session, room)
        member = self._select_member(session, room, profile_id) if members else None
        room_character = (
            self._member_character(session, room, member) if member else None
        )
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
            "players": module_data.players if module_data else {},
        }
        return self.repo.build_view(
            session,
            room,
            ruleset_info=ruleset_info,
            module_info=module_info,
            character_panel=asdict(panel),
            actor_character=room_character,
            members=members,
            current_member_id=member.id if member else None,
            viewer_profile_id=profile_id,
        )
