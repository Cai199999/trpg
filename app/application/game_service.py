import copy
import hashlib
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.application.a2a_feedback_service import A2AFeedbackService
from app.application.a2a_metrics import A2AMetricsService
from app.application.action_turn_service import (
    ActionTurnService,
    _acquire_db_action_lock,
    _action_lock_owner,
    _as_utc,
    _release_db_action_lock,
    _room_action_lock,
    _serialized_room_action,
)
from app.application.analytics_service import AnalyticsService, _elapsed_ms
from app.application.context_service import ContextService
from app.application.debug_snapshot import DebugSnapshotService, graph_snapshot
from app.application.diagnosis_service import diagnose_snapshots
from app.application.guidance_coordinator import GuidanceCoordinator
from app.application.host_plan_service import HostPlanService
from app.application.turn_settlement_service import TurnSettlementService
from app.application.narration_service import NarrationService
from app.application.node_resolution_service import NodeResolutionService
from app.application.turn_orchestrator import TurnOrchestrator
from app.application.guide_policy import pick_guidance_npc
from app.application.intent_classifier import IntentResult, classify_intent
from app.application.intent_classifier_llm import LlmIntentClassifier
from app.config import settings
from app.domain.agent_runtime import (
    LOAD_CONTEXT,
    NARRATE,
    PERSIST,
    PLAN,
    TOOL_LOOP,
    VALIDATE,
    AgentRuntimeAborted,
)
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.trace import (
    current_trace_id,
    new_trace_id,
    normalize_trace_id,
    current_trace_context,
    run_with_trace_snapshot,
    trace_scope,
    update_trace_context,
)
from app.application.adventure_settlement_service import AdventureSettlementService
from app.application.ai_director_agent import AIDirectorAgent
from app.application.ai_player_service import AIPlayerService
from app.application.agent_runtime_service import (
    ActionRuntimeHandle,
    AgentRuntimeService,
    begin_action_runtime,
)
from app.application.item_settlement_service import ItemSettlementService
from app.application.madness_service import MadnessService
from app.application.memory_service import MemoryService
from app.application.story_memory_service import StoryMemoryService
from app.application.mode_agent import agent_config_for_room, ruleset_modes
from app.application.narration_guard import NarrationGuard
from app.application.narration_validator import NarrationValidator
from app.application.semantic_review_service import SemanticReviewService
from app.domain.narration_pacing import cap_narration, cap_text
from app.domain.narrative_keyframe import evaluate_keyframe
from app.domain.story_ledgers import (
    audit_story_ledgers,
    normalize_world_change_zone,
)
from app.domain.story_blueprint import create_story_blueprint
from app.application.keeper_policy import (
    all_behavior_flag_names,
    behavior_flag_names,
    behavior_for_trust,
    trust_label,
)
from app.application.prompt_metrics import context_sections
from app.application.replan_service import is_recovery_node
from app.application.retrieval_service import RetrievalService
from app.application.ruleset_registry import RuleSetRegistry
from app.application.story_generator_service import (
    StoryGeneratorService,
    should_use_layered_story,
)
from app.application.story_prefetch_service import (
    StoryPrefetchService,
    request_signature,
)
from app.application.story_prep_service import StoryPrepService
from app.application.kp_ooc_service import (
    build_kp_ooc_context,
    build_public_snapshot,
    public_chat_history,
    public_progress_summary,
    sanitize_public_kp_reply,
)
from app.application.story_blueprint_service import StoryBlueprintService
from app.application.story_longform_service import StoryLongformService
from app.application.story_gate_service import aggregate_gates
from app.application.story_pipeline_service import StoryPipelineService
from app.application.story_service import StoryService
from app.application.world_change_audit import WorldChangeAuditService
from app.application.action_option_agent import (
    ActionOptionAgent,
    build_visible_interaction_context,
)
from app.domain.choice_options import build_choice_options, public_options
from app.domain.coc_intents import INTENTS
from app.domain.content import ContentPack
from app.domain.agent_feedback import (
    decode_agent_feedback_comment,
    normalize_feedback_agent_type,
)
from app.domain.errors import GameError
from app.domain.item_visibility import public_item_visible
from app.domain.immersion_guard import (
    is_explicit_refusal,
    is_meta_probe,
    is_prompt_injection,
    refusal_text,
    soft_refusal_text,
)
from app.domain.character_readiness import (
    PENDING_CHARACTER_LABEL,
    is_character_incomplete,
)
from app.domain.play_mode import room_play_mode
from app.domain.story_briefing import prep_synopsis_text
from app.domain.room_state import assert_transition, should_skip_story_prep
from app.domain.session_overlay import effective_run_sheet
from app.domain.story_graph import (
    available_ending_choices,
    condition_matches,
    ending_choice_options,
    ending_kind,
    ending_title,
    infer_ending_choice,
    select_ending,
)
from app.domain.rulesets.base import RuleSet
from app.domain.views import SessionView
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    Event,
    ItemInstance,
    Room,
    RoomCharacter,
    RoomMember,
    Scene,
    SecretThread,
    utcnow,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMClient, LLMResult
from app.rulesets.custom_d100.common import active_sheet
from app.rulesets.factory import default_registry
from app.tools.registry import GameContext, ToolRegistry

def _ledger_summary(ledgers: dict[str, Any]) -> dict[str, Any]:
    """快照用台账摘要：只存计数与关键 ID，不重复整本账。"""
    facts = ledgers.get("facts") or {}
    characters = ledgers.get("characters") or {}
    world = ledgers.get("world") or {}
    foreshadowing = ledgers.get("foreshadowing") or {}
    return {
        "facts_confirmed": len(facts.get("confirmed") or []),
        "facts_planned": len(facts.get("planned") or []),
        "characters": len(characters.get("members") or []),
        "npcs": len(characters.get("npcs") or []),
        "world_locations": len(world.get("locations") or []),
        "world_events": len(world.get("world_events") or []),
        "world_changes": len(world.get("world_changes") or []),
        "foreshadowing": foreshadowing.get("summary") or {},
    }


class GameService:
    """用例层：编排房间、Agent、工具和事件；不写 SQL。"""

    def __init__(
        self,
        repo: GameRepository | None = None,
        llm: LLMClient | None = None,
        tools: ToolRegistry | None = None,
        context_service: ContextService | None = None,
        memory_service: MemoryService | None = None,
        story_memory_service: StoryMemoryService | None = None,
        retrieval_service: RetrievalService | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
        analytics: AnalyticsService | None = None,
        debug_snapshots: DebugSnapshotService | None = None,
        narration_validator: NarrationValidator | None = None,
        semantic_reviewer: SemanticReviewService | None = None,
        intent_preclassifier: LlmIntentClassifier | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.analytics = analytics or AnalyticsService()
        self.debug_snapshots = debug_snapshots or DebugSnapshotService()
        if llm is None:
            from app.infrastructure.llm.factory import get_llm_client

            llm = get_llm_client()
        self.llm = llm
        self.tools = tools or ToolRegistry(self.repo, analytics=self.analytics)
        self.retrieval_service = retrieval_service or RetrievalService(self.repo)
        self.context_service = context_service or ContextService(
            self.repo, retrieval_service=self.retrieval_service
        )
        self.memory_service = memory_service or MemoryService(self.repo)
        self.story_memory_service = story_memory_service or StoryMemoryService(
            self.repo
        )
        self.madness = MadnessService(self.repo)
        self.host_plan = HostPlanService(self.repo)
        self.turn_settlement = TurnSettlementService(self.repo)
        self.guidance = GuidanceCoordinator(self.repo)
        self.story_prep = StoryPrepService(self.repo, llm=self.llm)
        self.story_blueprint = StoryBlueprintService(self.repo)
        self.story_longform = StoryLongformService(self.repo)
        self.story_generator = StoryGeneratorService()
        self.story_service = StoryService()
        self.narration_guard = NarrationGuard()
        self.narration_service = NarrationService(
            narration_guard=self.narration_guard
        )
        self.narration_validator = narration_validator or NarrationValidator()
        self.semantic_reviewer = semantic_reviewer or SemanticReviewService()
        self.world_change_audit = WorldChangeAuditService()
        self.action_option_agent = ActionOptionAgent()
        self.turn_orchestrator = TurnOrchestrator(
            self.repo, intent_preclassifier=intent_preclassifier
        )
        self.intent_preclassifier = self.turn_orchestrator.intent_preclassifier
        # 房间级软缓存：上一轮 LLM hint，仅用于补强提示裁剪，不落库。
        self._intent_cache = self.turn_orchestrator.intent_cache
        self.item_settlement = ItemSettlementService(self.repo)
        self.adventure_settlement = AdventureSettlementService(self.repo)
        self.ai_players = AIPlayerService()
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()
        self.agent_runtime = AgentRuntimeService(self.repo)
        self.node_resolution = NodeResolutionService(
            self.repo,
            self.tools,
            resolve_room_ruleset=self._resolve_room_ruleset,
        )
        self.action_turn = ActionTurnService(
            self.repo,
            self.tools,
            require_room=self._require_room,
            select_action_member=self._select_action_member,
            member_character=self._member_character,
            resolve_room_ruleset=self._resolve_room_ruleset,
            tool_context=self._tool_context,
            trace_tool_call=self._trace_tool_call,
            dedupe_check_calls=self._dedupe_check_calls,
            can_resolve_node=self._can_resolve_node,
        )

    def create_session(self) -> SessionView:
        with db_session() as session:
            room = self.repo.create_demo_session(session)
            return self._build_view(session, room)

    def get_session(
        self, session_id: int, profile_id: int | None = None
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            # 前端轮询会走这里；满足静默时间与轮次后由服务端补发独立提示。
            self._maybe_offer_hint(session, room)
            return self._build_view(session, room, profile_id=profile_id)

    def _validate_start_conditions(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        *,
        mark_host_ready: bool = True,
    ) -> list[RoomMember]:
        """校验开局条件并返回玩家成员列表（不调用 LLM，可重复执行）。"""
        self._require_host(room, profile_id)
        members = self.repo.list_members(session, room.id)
        players = (
            [member for member in members if member.role != "gm"]
            if room.dm_mode
            else members
        )
        if len(players) < room.min_players:
            raise GameError(
                "MIN_PLAYERS",
                f"至少需要 {room.min_players} 名玩家才能开局",
                409,
            )
        # 开始游戏前强制校验所有玩家角色已完成（含 AI 待添加占位与未创建角色的人类玩家）。
        incomplete_labels: list[str] = []
        for member in players:
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if is_character_incomplete(room_character):
                if member.is_ai:
                    label = f"AI 同伴 {member.seat_no}"
                else:
                    profile = (
                        self.repo.get_profile(session, member.profile_id)
                        if member.profile_id
                        else None
                    )
                    label = (
                        profile.display_name
                        if profile is not None
                        else f"玩家 {member.seat_no}"
                    )
                incomplete_labels.append(label)
        if incomplete_labels:
            raise GameError(
                "CHARACTER_INCOMPLETE",
                "请完善角色：" + "、".join(incomplete_labels),
                409,
            )
        # 房主点击“开始游戏”视为房主自己的准备确认；其他玩家仍需准备。
        host_member = None
        if not room.dm_mode:
            host_member = next(
                (member for member in players if member.role == "host"),
                None,
            )
            if (
                host_member is not None
                and not host_member.ready
                and mark_host_ready
            ):
                host_member.ready = True
        if any(
            not member.ready
            and not (
                not mark_host_ready and host_member is not None and member is host_member
            )
            for member in players
        ):
            raise GameError(
                "READY_REQUIRED",
                "还有玩家未准备",
                409,
            )
        if room.dm_mode:
            for member in players:
                room_character = session.scalar(
                    select(RoomCharacter).where(
                        RoomCharacter.room_id == room.id,
                        RoomCharacter.member_id == member.id,
                    )
                )
                if (
                    room_character is None
                    or room_character.approval_status != "approved"
                ):
                    raise GameError(
                        "APPROVAL_REQUIRED",
                        "还有玩家的角色卡未批准",
                        409,
                    )
        return players

    def start(
        self,
        session_id: int,
        profile_id: int | None = None,
        *,
        trace_id: str = "",
    ) -> SessionView:
        """开局用例门面：建立 Trace 上下文后委托 _start_impl。"""
        resolved = normalize_trace_id(trace_id, prefix="start")
        with trace_scope(
            trace_id=resolved,
            request_id=resolved,
            room_id=int(session_id),
            profile_id=profile_id,
            source="start",
        ):
            return self._start_impl(session_id, profile_id)

    def _start_impl(self, session_id: int, profile_id: int | None = None) -> SessionView:
        fallback = "你们下一步做什么？"
        start_turn = secrets.token_hex(6)
        update_trace_context(
            room_id=int(session_id),
            turn_id=start_turn,
            profile_id=profile_id,
        )
        # 1) 短事务：校验开局条件并收集正式故事生成请求，不调用 LLM、不持有长事务。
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
            players = self._validate_start_conditions(
                session, room, profile_id, mark_host_ready=False
            )
            story_prep = self._prepare_generated_story(session, room, players)
        # 2) 事务外：等待预生成或调用故事生成模型，长耗时 LLM 不占数据库事务/行锁。
        generated_story = (
            self._generate_formal_story(story_prep)
            if story_prep is not None
            else None
        )
        # 3) 短事务：行锁读取最新房间，写入正式故事并完成开局状态切换与上下文组装。
        with db_session() as session:
            room = self.repo.lock_room(session, session_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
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
            players = self._validate_start_conditions(session, room, profile_id)
            if (
                story_prep is not None
                and generated_story is not None
                and (room.state_json or {}).get("story_stage") == "draft"
            ):
                self._apply_generated_story(
                    session, room, story_prep, generated_story
                )
            party_warnings = self._party_warnings(session, room, players)
            assert_transition(room.status, "playing")
            if room.dm_mode:
                actor = next(
                    (
                        member
                        for member in players
                        if self._member_character(session, room, member) is not None
                    ),
                    players[0],
                )
            else:
                actor = self._select_member(session, room, profile_id)
            actor_member_id = int(actor.id)
            actor_profile_id = actor.profile_id
            room.status = "playing"
            room.started_at = utcnow()
            state = dict(room.state_json or {})
            from app.application.quality_experiment_service import (
                assignment_for_room as _assign_quality_experiment,
            )

            _experiment = _assign_quality_experiment(room.id, state)
            if _experiment.get("enabled"):
                if state.get("quality_experiment") != _experiment:
                    state["quality_experiment"] = _experiment
                    self.repo.update_state(session, room, state)
                self.repo.append_event(
                    session,
                    room,
                    "quality.experiment.assigned",
                    "system",
                    "dm",
                    "system",
                    None,
                    {
                        "experiment_id": _experiment.get("experiment_id"),
                        "variant": _experiment.get("variant"),
                        "room_id": room.id,
                    },
                    canon=False,
                )
            # AI 同伴只提议不执行行动，不占主场景行动轮次；严格轮转仅约束真人与 GM 席位。
            order = [int(member.id) for member in players if not member.is_ai]
            if order:
                state["turn_order"] = order
                state["turn_index"] = 0
                state["turn_member_id"] = order[0]
                state["turn_member_name"] = self._turn_member_name(
                    session, room.id, order[0]
                )
                state["turn_started_at"] = time.time()
                state["turn_timeout_extended"] = False
                self.repo.update_state(session, room, state)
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
            if party_warnings:
                state = dict(room.state_json or {})
                state["party_warnings"] = party_warnings
                self.repo.update_state(session, room, state)
                self.repo.append_event(
                    session,
                    room,
                    "party.warning",
                    "table",
                    "table",
                    "system",
                    None,
                    {"warnings": party_warnings},
                )
            # 开局进入首个节点：单独记录，便于按节点对齐 Agent 行为。
            initial_node = str((room.state_json or {}).get("current_node_id") or "")
            if initial_node:
                self.analytics.record_interaction(
                    session,
                    room,
                    profile_id=None,
                    input_type="node_enter",
                    node_id=initial_node,
                )
            fallback = (room.run_sheet_json or {}).get("opening") or fallback
            self.story_memory_service.update_room_memory(
                session, room, turn_id=start_turn
            )

        # 3b) 短读事务：行锁释放后再组装开场上下文（检索/投影不占用房间写锁）。
        with db_session() as session:
            room = self._require_room(session, session_id)
            actor_member = session.get(RoomMember, actor_member_id)
            if actor_member is None:
                raise GameError("MEMBER_NOT_FOUND", "行动成员不存在", 404)
            actor_character = self._member_character(session, room, actor_member)
            actor_secret_line = str(
                active_sheet(actor_character).get("secret_line") or ""
            )
            ruleset, pack = self._resolve_room_ruleset(session, room)
            start_context = self.context_service.build(
                session,
                room,
                "start",
                "",
                ruleset=ruleset,
                pack=pack,
                phase="start",
                actor_character=actor_character,
                viewer_profile_id=actor_profile_id,
                visibility="table",
                turn_id=start_turn,
            )
            if room.dm_mode and not should_skip_story_prep(
                room.story_source, bool(room.dm_mode)
            ):
                story_brief = (room.state_json or {}).get("story_brief") or {}
                start_context["story_brief"] = story_brief
                if story_brief.get("synopsis"):
                    fallback = f"{story_brief['synopsis']}\n\n{fallback}"

        result, llm_error = self._safe_respond(start_context, fallback)
        start_error_kind = (result.meta or {}).get("error_kind") if llm_error else None
        start_options: dict[str, Any] = {}
        if not llm_error:
            start_options = self.action_option_agent.generate(
                narration=result.narration or fallback,
                context=build_visible_interaction_context(start_context),
                room_id=session_id,
            )

        with db_session() as session:
            room = self.repo.lock_room(session, session_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            # LLM 不可用时不要用错误文案当开场白：改用模组自带的固定开场，
            # 另发一条系统消息说明降级原因。
            opening_text = fallback if llm_error else (result.narration or fallback)
            guard = self.narration_guard.inspect(
                opening_text,
                room.run_sheet_json,
                private_terms=[actor_secret_line],
            )
            opening_text = self._normalize_known_phrases(
                guard.text.strip(), room.run_sheet_json
            ) or fallback
            if settings.narration_pressure_cap_enabled:
                # 开场同样按节奏截断，避免每局开场都是一大段描写。
                opening_text = cap_narration(
                    opening_text,
                    start_context.get("scene_pressure"),
                    caps={
                        "high": settings.narration_high_max_chars,
                        "normal": settings.narration_normal_max_chars,
                        "low": settings.narration_low_max_chars,
                    },
                )
            opening_text = self.narration_guard.ensure_question(opening_text)
            start_event = self.repo.append_event(
                session,
                room,
                "narrative.completed",
                "table",
                "table",
                "ai",
                None,
                {
                    "text": opening_text,
                    "flagged": guard.issues,
                    "proposed": True,
                },
                canon=False,
            )
            if llm_error:
                self.repo.append_event(
                    session,
                    room,
                    "system.message",
                    "system",
                    "table",
                    "system",
                    None,
                    {
                        "text": self._llm_error_text(
                            start_error_kind or "unavailable", used_preset=True
                        ),
                        "error_kind": start_error_kind,
                    },
                )
            if start_options.get("options"):
                state = dict(room.state_json or {})
                state["action_options"] = {
                    **start_options,
                    "turn_id": start_turn,
                    "narration_seq": start_event.seq,
                }
                self.repo.update_state(session, room, state)
            start_usage = self._usage_summary(result)
            start_prompt_sections = self._prompt_sections(result, start_context)
            self.analytics.record_interaction(
                session,
                room,
                profile_id=actor_profile_id,
                input_type="session_start",
                node_id=str((room.state_json or {}).get("current_node_id") or ""),
                narration_seq=start_event.seq,
                fallback=bool(llm_error),
                llm_calls=start_usage["calls"],
                prompt_tokens=start_usage["prompt_tokens"],
                completion_tokens=start_usage["completion_tokens"],
                total_tokens=start_usage["total_tokens"],
                turn_id=start_turn,
            )
            current_node = str((room.state_json or {}).get("current_node_id") or "")
            start_keyframe = (
                start_context.get("scene_keyframe")
                if isinstance(start_context.get("scene_keyframe"), dict)
                else {}
            )
            start_keyframe_violations = evaluate_keyframe(
                start_keyframe,
                opening_text or fallback,
                ending=False,
            )
            start_ledgers = {
                "characters": start_context.get("character_ledger") or {},
                "facts": start_context.get("fact_ledger") or {},
                "world": start_context.get("world_ledger") or {},
                "foreshadowing": start_context.get("foreshadowing_ledger") or {},
            }
            start_ledger_audit = audit_story_ledgers(
                start_ledgers,
                run_sheet=room.run_sheet_json or {},
                state=dict(room.state_json or {}),
                narrative=opening_text or fallback,
                viewer_profile_id=actor_profile_id,
                ending=False,
            )
            self.debug_snapshots.record(
                session,
                room,
                turn_id=start_turn,
                player_input="",
                entry_kind="session_start",
                intent_label="session_start",
                intent_source="system",
                current_node=current_node,
                rag_retrieval=start_context.get("retrieval"),
                raw_llm_output={"start": result.narration},
                final_narrative=guard.text.strip() or fallback,
                narrative_keyframe=start_keyframe,
                keyframe_violations=start_keyframe_violations,
                ledger_audit=start_ledger_audit,
                ledger_summary=_ledger_summary(start_ledgers),
                ending_reachability=graph_snapshot(
                    room.run_sheet_json, current_node, room.state_json
                ),
                extra={
                    "llm_error": llm_error,
                    "fallback": bool(llm_error),
                    "guard_issues": guard.issues,
                    "usage": start_usage,
                    "prompt_sections": {"start": start_prompt_sections},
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
                    {
                        "phase": "start",
                        "reason": llm_error,
                        "error_kind": (result.meta or {}).get("error_kind"),
                    },
                )
        # 开局叙事提交后，让所有 AI 同伴依次简短自我介绍；再返回开局视图。
        self.ensure_ai_introductions(session_id)
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self._build_view(session, room, profile_id=profile_id)

    @_serialized_room_action
    def act(
        self,
        session_id: int,
        text: str,
        profile_id: int | None = None,
        *,
        input_type: str = "free_text",
        selected_option: str | None = None,
        selected_index: int | None = None,
        client_elapsed_ms: int | None = None,
        edit_count: int = 0,
        visibility: str = "table",
        member_id: int | None = None,
        scene_id: str | None = None,
        on_delta=None,
        skip_gm_approval: bool = False,
        choice: str | None = None,
        trace_id: str = "",
    ) -> SessionView:
        """行动回合用例门面：并发锁 + Trace 上下文在此收口，具体节点委托 _act_impl。"""
        resolved = normalize_trace_id(trace_id, prefix="act")
        with trace_scope(
            trace_id=resolved,
            request_id=resolved,
            room_id=int(session_id),
            profile_id=profile_id,
            source="action",
        ):
            return self._act_impl(
                session_id,
                text,
                profile_id,
                input_type=input_type,
                selected_option=selected_option,
                selected_index=selected_index,
                client_elapsed_ms=client_elapsed_ms,
                edit_count=edit_count,
                visibility=visibility,
                member_id=member_id,
                scene_id=scene_id,
                on_delta=on_delta,
                skip_gm_approval=skip_gm_approval,
                choice=choice,
                trace_id=resolved,
            )

    def _act_impl(
        self,
        session_id: int,
        text: str,
        profile_id: int | None = None,
        *,
        input_type: str = "free_text",
        selected_option: str | None = None,
        selected_index: int | None = None,
        client_elapsed_ms: int | None = None,
        edit_count: int = 0,
        visibility: str = "table",
        member_id: int | None = None,
        scene_id: str | None = None,
        on_delta=None,
        skip_gm_approval: bool = False,
        choice: str | None = None,
        trace_id: str = "",
    ) -> SessionView:
        text = text.strip()
        if not text:
            raise GameError("EMPTY_ACTION", "行动不能为空", 422)
        started_perf = time.perf_counter()
        phase_timings: dict[str, float] = {}
        turn_id = secrets.token_hex(6)
        if not trace_id:
            trace_id = current_trace_id() or new_trace_id("act")
        update_trace_context(
            room_id=int(session_id),
            turn_id=turn_id,
            profile_id=profile_id,
        )
        normalized_input = (
            input_type
            if input_type
            in {
                "free_text",
                "option",
                "quick_action",
            }
            else "free_text"
        )

        # 1) 短事务：写行动事件并组装规划上下文。
        turn_snapshot: dict[str, Any] | None = None
        hook_followups: list[dict[str, Any]] = []
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError(
                    "ROOM_NOT_PLAYING",
                    f"房间当前状态为 {room.status}，不能行动",
                    409,
                )
            member = self._select_action_member(session, room, profile_id, member_id)
            if member.role == "gm":
                raise GameError(
                    "GM_CANNOT_ACT",
                    f"{master_label_for_ruleset(room.ruleset_id)}请通过 AI 辅助面板发送叙事",
                    403,
                )
            actor_character = self._member_character(session, room, member)
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            # 世界时钟可能在上一回合后推进：先结算已到期的短暂疯狂，
            # 再拍本回合快照，保证到期恢复不会被无效回合回滚掉。
            self._expire_madness(session, room)
            # 无效回合（模型不可用/叙事失败）需要完整回滚本回合的行动、
            # 状态、角色、道具、场景与事件，不能推进时钟或剧情时间。
            turn_snapshot = self._capture_turn_snapshot(session, room)
            shared_state = dict(room.state_json or {})
            scene_row = self.repo.get_scene(session, room.id)
            base_scene_json = (scene_row.scene_json if scene_row else None) or {}
            participant_name = str(active_sheet(actor_character).get("name") or "玩家")
            # 场景：main 是队伍共享主线；solo:<...> 是独立并行场景。
            # 单独场景有自己的一份状态，可由一名或多名玩家共同参与。
            requested_scene_id = scene_id
            scene_id = "main"
            solo_state: dict[str, Any] | None = None
            participants: list[int] = []
            if visibility == "solo" and member.profile_id:
                scene_id, solo_state, shared_state = self._ensure_solo_scene(
                    shared_state,
                    room,
                    member.profile_id,
                    join_scene_id=requested_scene_id,
                    scene_json=base_scene_json,
                    participant_name=participant_name,
                )
                participants = [
                    int(item)
                    for item in (
                        (shared_state.get("scene_states") or {})
                        .get(scene_id, {})
                        .get("participants")
                        or []
                    )
                ]
                self.repo.update_state(session, room, shared_state)
            elif member.profile_id:
                membership = dict(shared_state.get("scene_membership") or {})
                if str(member.profile_id) in membership:
                    # 直接发公开行动时自动归队，避免玩家停留在旧单独场景。
                    shared_state = self._merge_solo_scene(
                        shared_state, member.profile_id
                    )
                    self.repo.update_state(session, room, shared_state)
            if scene_id != "main" and len(participants) > 1:
                action_visibility = f"scene:{scene_id}"
            elif visibility == "solo" and member.profile_id:
                action_visibility = f"player:{member.profile_id}"
            else:
                action_visibility = "table"
            # 发言权/行动顺序：主场景按 turn_order 轮转；单独行动不受主线顺序限制。
            if visibility != "solo":
                turn_order = [int(item) for item in (shared_state.get("turn_order") or [])]
                current_turn = int(shared_state.get("turn_member_id") or 0)
                current_seat = (
                    session.get(RoomMember, current_turn) if current_turn else None
                )
                # 旧房间可能残留 AI 席位在 turn_order 中；AI 只提议，不应阻塞人类行动。
                if (
                    turn_order
                    and current_turn
                    and not member.is_ai
                    and (current_seat is None or not current_seat.is_ai)
                    and int(member.id) != current_turn
                ):
                    name = str(shared_state.get("turn_member_name") or "同伴")
                    self._record_turn_violation(
                        session_id,
                        kind="out_of_turn",
                        profile_id=profile_id,
                        member_id=member.id,
                        expected_member_id=current_turn,
                        turn_id=turn_id,
                        visibility=visibility,
                    )
                    raise GameError(
                        "NOT_YOUR_TURN",
                        f"现在轮到「{name}」行动；你可以先在讨论区商量",
                        409,
                    )
            # 人类 GM 审批流：dm_mode + 房间设置开启时，玩家行动先挂起等待 GM 处理。
            if (
                not skip_gm_approval
                and room.dm_mode
                and visibility != "solo"
                and member.role != "gm"
                and bool(((shared_state.get("settings") or {}).get("gm_approval_enabled")))
            ):
                pending = shared_state.get("pending_gm_approval")
                if isinstance(pending, dict) and pending.get("id"):
                    raise GameError(
                        "GM_APPROVAL_PENDING",
                        f"{master_label_for_ruleset(room.ruleset_id)}的上一条审批尚未处理",
                        409,
                    )
                approval_id = secrets.token_hex(6)
                pending_payload = {
                    "id": approval_id,
                    "profile_id": member.profile_id,
                    "member_id": member.id,
                    "text": text,
                    "input_type": normalized_input,
                    "visibility": visibility,
                    "scene_id": requested_scene_id,
                    "created_at": utcnow().isoformat(),
                    "turn_id": turn_id,
                }
                shared_state["pending_gm_approval"] = pending_payload
                self.repo.update_state(session, room, shared_state)
                self.repo.append_event(
                    session,
                    room,
                    "gm.approval.requested",
                    "dm",
                    "dm",
                    "player",
                    member.id,
                    pending_payload,
                    canon=True,
                )
                return self._build_view(session, room, profile_id=profile_id)
            # 信任是共享世界状态：先在世界时钟上结算衰减，再复制到本次
            # 行动的场景视图。单独场景不重复扣，但能看到主线已经变化的
            # 关系；否则玩家一进单独场景，NPC 关系就停在旧副本里。
            # 先结算到期的 NPC 主动事件，再让关系冷却：事件看到的是
            # 该时刻的信任，而不是冷却后的信任。
            self._process_npc_events(
                session,
                room,
                shared_state,
                member=member,
                actor_character=actor_character,
                scene_id=scene_id,
                visibility=action_visibility,
            )
            self._process_npc_trust_decay(session, room, shared_state)
            room_state = dict(solo_state or shared_state)
            if scene_id != "main":
                self._sync_shared_npc_trust(room_state, shared_state)
                self._save_scope_state(session, room, scene_id, room_state)
            # 延迟钩子后果：在玩家下一次行动前结算到期项，即使玩家没有
            # 推进关键节点，世界也不会停下来等他们。
            hook_followups = self._process_hook_followups(
                session,
                room,
                member,
                actor_character,
                room_state,
                scene_id=scene_id,
                visibility=action_visibility,
                turn_id=turn_id,
            )
            previous_node_id = room_state.get("current_node_id")
            repeated_narration = self._previous_attempt(
                room_state, previous_node_id, text
            )
            # P1-1：每个行动回合进入显式 Agent Runtime 节点图；先回收本房间
            # 超时/崩溃遗留的 running run（置 interrupted，可恢复/重试）。
            self.agent_runtime.recover_stale_runs(
                room_id=room.id, session=session
            )
            runtime = begin_action_runtime(
                self.agent_runtime,
                session,
                room_id=room.id,
                turn_id=turn_id,
                input_payload={
                    "session_id": int(session_id),
                    "profile_id": profile_id,
                    "member_id": int(member.id),
                    "text": text,
                    "input_type": normalized_input,
                    "selected_option": selected_option,
                    "selected_index": selected_index,
                    "visibility": action_visibility,
                    "scene_id": scene_id,
                    "previous_node_id": previous_node_id,
                    "client_elapsed_ms": client_elapsed_ms,
                    "edit_count": int(edit_count or 0),
                    "choice": choice,
                    "trace_id": trace_id,
                },
                lock_owner=_action_lock_owner(),
            )
            self.repo.append_event(
                session,
                room,
                "action.declared",
                "table",
                action_visibility,
                "player",
                member.id,
                {
                    "text": text,
                    "member_id": member.id,
                    "author_name": (
                        profile.display_name
                        if profile
                        else (
                            str(active_sheet(actor_character).get("name") or "同伴")
                            if member.is_ai
                            else "玩家"
                        )
                    ),
                    "turn_id": turn_id,
                    "ai": bool(member.is_ai),
                    "input_type": normalized_input,
                    "edit_count": int(edit_count or 0),
                    "client_elapsed_ms": client_elapsed_ms,
                },
            )
            if is_prompt_injection(text):
                # 只读记录：命中后仍走完整模型与完整工具，不硬拒玩家输入。
                self.repo.append_event(
                    session,
                    room,
                    "safety.injection",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "text": text,
                        "turn_id": turn_id,
                        "visibility": action_visibility,
                    },
                )
            if is_explicit_refusal(text):
                runtime.short_circuit(
                    LOAD_CONTEXT,
                    reason="explicit_refusal",
                    artifact={
                        "short_circuit": "explicit_refusal",
                        "visibility": action_visibility,
                        "previous_node_id": previous_node_id,
                    },
                    session=session,
                )
                return self._handle_explicit_refusal(
                    session,
                    room,
                    member,
                    profile,
                    text,
                    turn_id,
                    normalized_input,
                    selected_option,
                    selected_index,
                    client_elapsed_ms,
                    edit_count,
                    started_perf,
                    previous_node_id,
                    visibility=action_visibility,
                )
            if is_meta_probe(text):
                runtime.short_circuit(
                    LOAD_CONTEXT,
                    reason="meta_probe",
                    artifact={
                        "short_circuit": "meta_probe",
                        "visibility": action_visibility,
                        "previous_node_id": previous_node_id,
                    },
                    session=session,
                )
                return self._soft_refuse(
                    session,
                    room,
                    member,
                    profile,
                    text,
                    turn_id,
                    normalized_input,
                    selected_option,
                    selected_index,
                    client_elapsed_ms,
                    edit_count,
                    started_perf,
                    previous_node_id,
                    visibility=action_visibility,
                )
            if repeated_narration:
                # 同一节点用相同/相似理由重复尝试：不再掷骰，复述上一次表达。
                runtime.short_circuit(
                    LOAD_CONTEXT,
                    reason="repeated_action",
                    artifact={
                        "short_circuit": "repeated_action",
                        "visibility": action_visibility,
                        "previous_node_id": previous_node_id,
                    },
                    session=session,
                )
                self.repo.append_event(
                    session,
                    room,
                    "narrative.completed",
                    "table",
                    action_visibility,
                    "ai",
                    None,
                    {
                        "text": "你重复了刚才的做法，得到的是同样的回应：\n\n"
                        + repeated_narration,
                        "repeated": True,
                        "flagged": [],
                        "proposed": True,
                        "progress": {
                            "status": "repeat",
                            "label": "重复行动",
                            "node_advanced": False,
                            "clues_gained": [],
                            "npc_trust_delta": 0,
                            "check_state": None,
                            "fallback": False,
                        },
                    },
                    canon=False,
                )
                state = dict(solo_state or room.state_json or {})
                before_clock = int(state.get("clock_min", 0) or 0)
                state["clock_min"] = before_clock + 1
                self._save_scope_state(session, room, scene_id, state)
                self.repo.append_event(
                    session,
                    room,
                    "state.changed",
                    "table",
                    action_visibility,
                    "system",
                    None,
                    {
                        "field": "clock_min",
                        "before": before_clock,
                        "after": before_clock + 1,
                        "reason": "turn_tick",
                        "turn_id": turn_id,
                    },
                    canon=False,
                )
                if scene_id == "main":
                    self._track_progress(session, room, previous_node_id)
                self.analytics.record_interaction(
                    session,
                    room,
                    profile_id=member.profile_id,
                    input_type=normalized_input,
                    action_text=text,
                    selected_option=selected_option,
                    selected_index=selected_index,
                    node_id=previous_node_id,
                    decision_ms=client_elapsed_ms,
                    client_decision_ms=client_elapsed_ms,
                    edit_count=edit_count,
                    response_ms=(time.perf_counter() - started_perf) * 1000,
                    node_resolved=False,
                    repeated=True,
                    turn_id=turn_id,
                )
                intent = classify_intent(text, input_type=normalized_input)
                candidates, preconditions = self._routing_snapshot(
                    room.run_sheet_json, state, previous_node_id, text, None
                )
                # 提示与快照同事务：先发提示，快照才能记下本次引导策略与次数。
                self._maybe_offer_hint(session, room)
                guide_fields = self._guide_fields(room.state_json, previous_node_id)
                self.debug_snapshots.record(
                    session,
                    room,
                    turn_id=turn_id,
                    player_input=text,
                    entry_kind="repeated_action",
                    intent_label=intent.label,
                    intent_source="rule",
                    intent_confidence=intent.confidence,
                    intent_signals=intent.signals,
                    intent_alternatives=intent.alternatives,
                    current_node=previous_node_id,
                    candidate_next_nodes=candidates,
                    precondition_status=preconditions,
                    routing_decision={
                        "next": None,
                        "source": "no_resolution",
                        "repeated": True,
                    },
                    routing_reason="repeated_action",
                    guide_strategy=guide_fields["strategy"],
                    guide_attempt_count=guide_fields["attempt_count"],
                    final_narrative=(
                        "你重复了刚才的做法，得到的是同样的回应：\n\n"
                        + repeated_narration
                    ),
                    ending_reachability=graph_snapshot(
                        room.run_sheet_json, previous_node_id, state
                    ),
                    extra={
                        "repeated": True,
                        "guide": guide_fields["extra"],
                        "agent_runtime": runtime.summary(),
                    },
                )
                return self._build_view(session, room, profile_id=profile_id)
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
                viewer_profile_id=member.profile_id,
                state_override=room_state,
                visibility=action_visibility,
                turn_id=turn_id,
            )
            # 规划前先按玩家原文做一次确定性意图判断，仅用于裁剪工具描述；
            # 回合结束后仍会用实际工具结果重算一次，写入快照供诊断。
            rule_plan_intent = classify_intent(text, input_type=normalized_input)
            runtime.complete(
                LOAD_CONTEXT,
                artifact={
                    "scene_id": scene_id,
                    "visibility": action_visibility,
                    "previous_node_id": previous_node_id,
                    "room_state_version": int(room.state_version or 0),
                    "hook_followups": len(hook_followups),
                    "ruleset_id": str(ruleset.descriptor.id),
                    "input_type": normalized_input,
                    "context_items": len(plan_context.get("messages") or []),
                },
                session=session,
            )

        aborted = self._runtime_guard_or_abort(
            runtime,
            PLAN,
            session_id=session_id,
            profile_id=profile_id,
            turn_snapshot=turn_snapshot,
            turn_id=turn_id,
            visibility=action_visibility,
        )
        if aborted is not None:
            return aborted

        # LLM 预分类不占数据库事务；未启用时直接使用规则结果。
        plan_intent, intent_pre = self._preclassify_intent(text, rule_plan_intent)
        if intent_pre.get("used"):
            intent_cache = {"used": False, "source": "preclassifier"}
        else:
            # 没有预分类时，用上一轮 LLM hint 补强弱规则标签（不调模型）。
            plan_intent, intent_cache = self._cached_plan_intent(
                session_id, rule_plan_intent, text
            )
        plan_context["player_intent"] = plan_intent

        # 2) LLM 规划工具，不占数据库事务。
        plan_started = time.perf_counter()
        plan, plan_error = self._safe_respond(plan_context, "")
        phase_timings["plan_ms"] = round(
            (time.perf_counter() - plan_started) * 1000, 1
        )
        if plan_error:
            error_kind = str(
                (plan.meta or {}).get("error_kind")
                or self._llm_error_kind(plan_error)
            )
            runtime.fail(
                PLAN,
                message=str(plan_error or ""),
                error_kind=error_kind,
                code="AGENT_RUN_PLAN_FAILED",
            )
            return self._invalid_turn_response(
                session_id,
                profile_id,
                turn_snapshot,
                turn_id=turn_id,
                phase="plan",
                error=plan_error,
                error_kind=error_kind,
            )

        runtime.complete(
            PLAN,
            artifact={
                "intent": plan_intent.get("label"),
                "intent_source": intent_pre.get("source") or intent_cache.get("source"),
                "tool_calls": [
                    str((call or {}).get("tool") or "")
                    for call in (plan.tool_calls or [])
                    if isinstance(call, dict)
                ],
                "narration_chars": len(str(plan.narration or "")),
                "usage": dict((plan.meta or {}).get("usage") or {}),
            },
        )
        aborted = self._runtime_guard_or_abort(
            runtime,
            TOOL_LOOP,
            session_id=session_id,
            profile_id=profile_id,
            turn_snapshot=turn_snapshot,
            turn_id=turn_id,
            visibility=action_visibility,
        )
        if aborted is not None:
            return aborted

        # 3) 短事务：执行工具并落事件。
        # 第一次全部失败且可重试时回滚，避免把失败提示写进玩家时间线。
        tool_results, _ = self._execute_planned_tools(
            session_id,
            profile_id,
            plan,
            text,
            turn_id,
            visibility=action_visibility,
            member_id=member_id,
            state_override=room_state,
            scene_id=scene_id,
            rollback_on_all_failed=True,
            choice=choice,
        )
        plan_retry: dict[str, Any] | None = None
        if self._should_retry_plan(tool_results) and not plan_error:
            retry_errors = [
                str(result.get("error") or "")
                for result in tool_results
                if not result.get("ok")
            ]
            plan_context["retry_hint"] = self._plan_retry_hint(tool_results)
            retry_plan, retry_error = self._safe_respond(plan_context, "")
            plan_context.pop("retry_hint", None)
            if retry_error:
                # 重试规划失败：用原计划重新执行（第一次已回滚）。
                tool_results, _ = self._execute_planned_tools(
                    session_id,
                    profile_id,
                    plan,
                    text,
                    turn_id,
                    visibility=action_visibility,
                    member_id=member_id,
                    state_override=room_state,
                    scene_id=scene_id,
                    choice=choice,
                )
            else:
                plan = retry_plan
                plan_error = retry_error
                tool_results, _ = self._execute_planned_tools(
                    session_id,
                    profile_id,
                    plan,
                    text,
                    turn_id,
                    visibility=action_visibility,
                    member_id=member_id,
                    state_override=room_state,
                    scene_id=scene_id,
                    choice=choice,
                )
                plan_retry = {
                    "reason": retry_errors[:5],
                    "retry_tool_calls": len(retry_plan.tool_calls),
                }

        # 确定性离题触发：GM 未主动调用 resolve_node/dynamic_node 时，若玩家明确离开
        # 当前主线去探索剧本外地点，由分支 Agent 进入受控分支并挂起主线。
        tool_results = self._maybe_enter_offpath_branch(
            session_id,
            profile_id,
            tool_results,
            text,
            turn_id=turn_id,
            visibility=action_visibility,
            member_id=member_id,
            state_override=room_state,
            scene_id=scene_id,
        )

        # 确定性节点兜底必须在叙事之前：否则自动结算出的结局/推进
        # 不会进入本轮叙事上下文，玩家会看到普通回合后突然被宣告结局。
        early_auto = self._auto_resolve_before_narration(
            session_id,
            profile_id,
            tool_results,
            text,
            visibility=action_visibility,
            member_id=member_id,
            state_override=room_state,
            scene_id=scene_id,
            choice=choice,
        )
        if early_auto and early_auto.get("ok"):
            tool_results.append(
                {
                    "tool": "resolve_node",
                    "ok": True,
                    "result": early_auto.get("result") or {},
                    "error": early_auto.get("error"),
                    "code": early_auto.get("code"),
                    "policy": early_auto.get("policy"),
                    "auto": True,
                }
            )

        check_state, check_detail = self._extract_check_state(tool_results)
        runtime.complete(
            TOOL_LOOP,
            artifact={
                "tool_calls": [
                    {
                        "tool": str((item or {}).get("tool") or ""),
                        "ok": bool((item or {}).get("ok")),
                        "error": str((item or {}).get("error") or "")[:200] or None,
                        "code": (item or {}).get("code"),
                        "policy": (item or {}).get("policy"),
                        "idempotent_replay": bool(
                            (item or {}).get("idempotent_replay")
                        ),
                        "result_keys": sorted(
                            (item.get("result") or {}).keys()
                        )
                        if isinstance((item or {}).get("result"), dict)
                        else [],
                    }
                    for item in tool_results
                    if isinstance(item, dict)
                ],
                "tool_count": len(tool_results),
                "check_state": check_state,
                "plan_retry": plan_retry,
                "auto_resolve": bool(early_auto and early_auto.get("ok")),
            },
            metrics={
                "tool_count": len(tool_results),
                "check_state": check_state or "",
            },
        )
        aborted = self._runtime_guard_or_abort(
            runtime,
            VALIDATE,
            session_id=session_id,
            profile_id=profile_id,
            turn_snapshot=turn_snapshot,
            turn_id=turn_id,
            visibility=action_visibility,
        )
        if aborted is not None:
            return aborted

        choice_meta: dict[str, Any] = {
            "options": [],
            "count": 0,
            "distinct_targets": 0,
            "illusion": False,
        }
        validation_payload: dict[str, Any] = {}

        # 4) 短事务：组装叙事上下文。
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_action_member(session, room, profile_id, member_id)
            actor_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            if scene_id and scene_id != "main":
                # 工具可能已经推进单独场景；叙事必须读取最新场景状态。
                scene_entity = ((room.state_json or {}).get("scene_states") or {}).get(
                    scene_id
                ) or {}
                if isinstance(scene_entity.get("state"), dict):
                    solo_state = dict(scene_entity["state"])
            narrate_context = self.context_service.build(
                session,
                room,
                "action",
                text,
                ruleset=ruleset,
                pack=pack,
                phase="narrate",
                actor_character=actor_character,
                viewer_profile_id=member.profile_id,
                state_override=room_state,
                visibility=action_visibility,
                turn_id=turn_id,
            )
            narrate_context["tool_results"] = tool_results
            narrate_context["check_state"] = check_state
            narrate_context["check_detail"] = check_detail
            narrate_context["planned_stage_id"] = plan.meta.get("stage_id")
            narrate_context["new_items"] = self.action_turn.collect_new_items(
                session, room, turn_id
            )
            self.action_turn.apply_hook_followups(narrate_context, hook_followups)
            # 本轮 resolve_node 可能已经把房间推进到结局：让叙事阶段知道
            # 这是收束而不是普通回合，避免只弹红框提示而没有结局叙事。
            ending_meta_from_state = self.action_turn.ending_context(
                dict(room.state_json or {})
            )
            if ending_meta_from_state:
                narrate_context["phase"] = "ending"
                narrate_context["ending"] = ending_meta_from_state
            choice_state = dict(room.state_json or {})
            choice_node = next(
                (
                    item
                    for item in (room.run_sheet_json or {}).get("key_nodes", [])
                    if item.get("id") == choice_state.get("current_node_id")
                ),
                None,
            )
            choice_meta = build_choice_options(
                room.run_sheet_json or {},
                choice_node,
                choice_state,
                check_state or "auto",
                text,
            )
            narrate_context["choice_options"] = public_options(choice_meta)
            # 失败前进的系统代价必须进入本回合叙事，不能只落状态不落故事。
            self.action_turn.apply_resolve_context(narrate_context, tool_results)
            runtime.complete(
                VALIDATE,
                artifact={
                    "check_state": check_state,
                    "check_detail": str(check_detail or "")[:200],
                    "choice_count": len(choice_meta.get("options") or []),
                    "choice_illusion": bool(choice_meta.get("illusion")),
                    "ending_id": (
                        (narrate_context.get("ending") or {}).get("id")
                        if isinstance(narrate_context.get("ending"), dict)
                        else None
                    ),
                    "phase": narrate_context.get("phase"),
                    "required_facts_missing": list(
                        (narrate_context.get("context_meta") or {}).get(
                            "required_facts_missing", []
                        )
                        or []
                    ),
                    "context_messages": len(
                        narrate_context.get("messages") or []
                    ),
                },
                session=session,
            )
        interaction_context = build_visible_interaction_context(narrate_context)

        aborted = self._runtime_guard_or_abort(
            runtime,
            NARRATE,
            session_id=session_id,
            profile_id=profile_id,
            turn_snapshot=turn_snapshot,
            turn_id=turn_id,
            visibility=action_visibility,
        )
        if aborted is not None:
            return aborted

        # 5) LLM 叙事，不占数据库事务；可选流式回调。
        narrate_started = time.perf_counter()
        if (
            settings.narration_perspective_intermediate_enabled
            and (action_visibility != "table" or narrate_context.get("ending") or narrate_context.get("scene_pressure") == "high")
        ):
            perspective_context = dict(narrate_context)
            perspective_context["phase"] = "perspective"
            perspective_result, perspective_error = self._safe_respond(
                perspective_context, ""
            )
            focus = str(perspective_result.narration or "").strip()
            if not perspective_error and focus:
                narrate_context["perspective_keyframe"] = {"focus": focus[:240]}
        if on_delta is not None and hasattr(self.llm, "respond_stream"):
            def _timed_delta(chunk: str) -> None:
                if "first_token_ms" not in phase_timings:
                    phase_timings["first_token_ms"] = round(
                        (time.perf_counter() - narrate_started) * 1000, 1
                    )
                on_delta(chunk)

            try:
                narration = self.llm.respond_stream(narrate_context, _timed_delta)
                narrate_error = None
            except Exception:
                # 流式失败时回退普通叙事链路，避免整回合降级为空提示。
                narration, narrate_error = self._safe_respond(
                    narrate_context, "……"
                )
        else:
            narration, narrate_error = self._safe_respond(narrate_context, "……")
        phase_timings["narrate_ms"] = round(
            (time.perf_counter() - narrate_started) * 1000, 1
        )
        if not narrate_error and not narrate_context.get("ending"):
            # 候选行动预热：在叙事校验/后果审计期间后台生成，稍后 generate 直接取缓存。
            self.action_option_agent.prefetch(
                narration.narration,
                context=interaction_context,
                room_id=session_id,
            )
        usage = self._usage_summary(plan, narration)
        plan_prompt_sections = self._prompt_sections(plan, plan_context)
        narrate_prompt_sections = self._prompt_sections(narration, narrate_context)
        # 叙事后果审计与候选行动并行生成，降低回合尾部延迟；都不占数据库事务。
        world_changes: list[dict[str, Any]] = []
        already_recorded = any(
            item.get("tool") == "record_world_change" and item.get("ok")
            for item in tool_results
        )
        action_options: dict[str, Any] = {}
        need_world_audit = not narrate_error and not already_recorded
        need_action_options = not narrate_error and not narrate_context.get("ending")
        if need_world_audit and need_action_options:
            with ThreadPoolExecutor(max_workers=2) as pool:
                trace_snapshot = current_trace_context()
                world_future = pool.submit(
                    run_with_trace_snapshot,
                    trace_snapshot,
                    self.world_change_audit.extract,
                    action=text,
                    narration=narration.narration,
                    node_title=str(
                        (narrate_context.get("world") or {}).get("current_node") or ""
                    ),
                )
                options_future = pool.submit(
                    run_with_trace_snapshot,
                    trace_snapshot,
                    self.action_option_agent.generate,
                    narration=narration.narration,
                    context=interaction_context,
                    room_id=session_id,
                )
                world_changes = world_future.result()
                action_options = options_future.result()
        elif need_world_audit:
            world_changes = self.world_change_audit.extract(
                action=text,
                narration=narration.narration,
                node_title=str(
                    (narrate_context.get("world") or {}).get("current_node") or ""
                ),
            )
        elif need_action_options:
            action_options = self.action_option_agent.generate(
                narration=narration.narration,
                context=interaction_context,
                room_id=session_id,
            )
        if world_changes:
            world_changes = [
                {
                    **change,
                    "zone_id": normalize_world_change_zone(
                        room.run_sheet_json or {}, change.get("zone_id")
                    ),
                }
                for change in world_changes
                if isinstance(change, dict)
            ]
        resolve_result = next(
            (
                item
                for item in tool_results
                if item.get("tool") == "resolve_node" and item.get("ok")
            ),
            None,
        )
        resolution_source = ""
        if resolve_result is not None:
            resolution_source = (
                "auto"
                if bool((resolve_result.get("result") or {}).get("auto"))
                else "llm"
            )

        if not narrate_error:
            runtime.complete(
                NARRATE,
                artifact={
                    "narration_chars": len(str(narration.narration or "")),
                    "narration_sha256": hashlib.sha256(
                        str(narration.narration or "").encode("utf-8")
                    ).hexdigest()[:16],
                    "ending": bool(narrate_context.get("ending")),
                    "world_changes": len(world_changes),
                    "action_options": len(action_options.get("options") or []),
                    "usage": usage,
                },
                metrics={
                    "narrate_ms": float(phase_timings.get("narrate_ms") or 0.0),
                    "total_tokens": int(usage.get("total_tokens") or 0),
                },
            )
            aborted = self._runtime_guard_or_abort(
                runtime,
                PERSIST,
                session_id=session_id,
                profile_id=profile_id,
                turn_snapshot=turn_snapshot,
                turn_id=turn_id,
                visibility=action_visibility,
            )
            if aborted is not None:
                return aborted

        # 6) 短事务：写叙事、时钟与记忆摘要。
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_action_member(session, room, profile_id, member_id)
            actor_character = self._member_character(session, room, member)
            # 节点兜底已在叙事前完成；这里只读取结果，避免结局在叙事之后
            # 才落库，导致玩家看到普通回合后突然被宣告结局。
            # 先判断本回合是否有实质收获：节点推进、线索、NPC 信任都算。
            # 有收获的“背景调查”回合不应累计卡关计时，否则会误触发提示。
            shared_now = dict(room.state_json or {})
            if scene_id and scene_id != "main":
                scene_entity = (shared_now.get("scene_states") or {}).get(
                    scene_id
                ) or {}
                state = dict(scene_entity.get("state") or {})
            else:
                state = shared_now
            clues_before = set(room_state.get("clues") or [])
            clues_gained = [
                str(clue_id)
                for clue_id in (state.get("clues") or [])
                if clue_id not in clues_before
            ]
            npc_trust_delta = self._npc_trust_delta(tool_results)
            node_advanced = bool(
                previous_node_id and state.get("current_node_id") != previous_node_id
            )
            beat_progress = next(
                (
                    item.get("result")
                    for item in tool_results
                    if item.get("tool") == "resolve_node"
                    and item.get("ok")
                    and isinstance(item.get("result"), dict)
                    and item["result"].get("partial")
                ),
                None,
            )
            productive = (
                node_advanced
                or bool(clues_gained)
                or npc_trust_delta > 0
                or bool(beat_progress)
            )
            # 节点是否有推进决定“卡关计时”是否归零；单独场景不共用队伍计时。
            if scene_id == "main":
                self._track_progress(
                    session, room, previous_node_id, productive=productive
                )
            narrate_failed = bool(narrate_error)
            narrate_error_kind = (
                (narration.meta or {}).get("error_kind") if narrate_failed else None
            )
            shared_now = dict(room.state_json or {})
            if scene_id and scene_id != "main":
                scene_entity = (shared_now.get("scene_states") or {}).get(
                    scene_id
                ) or {}
                state = dict(scene_entity.get("state") or {})
            else:
                state = shared_now
            progress = self._turn_progress(
                node_advanced=node_advanced,
                ending_reached=bool(state.get("ending_id")),
                clues_gained=clues_gained,
                npc_trust_delta=npc_trust_delta,
                check_state=check_state,
                fallback=narrate_failed,
                beat_progress=beat_progress,
            )
            if narrate_failed:
                # 无效回合完整回滚：不保留行动/工具/检定/道具/时钟变化，
                # 不增加剧情时间与回合计数，只留下系统提示和无效回合审计。
                runtime.fail(
                    NARRATE,
                    message=str(narrate_error or ""),
                    error_kind=str(narrate_error_kind or "unavailable"),
                    code="AGENT_RUN_NARRATE_FAILED",
                    session=session,
                )
                self._restore_turn_snapshot(session, room, turn_snapshot)
                self._append_invalid_turn_records(
                    session,
                    room,
                    turn_id=turn_id,
                    phase="narrate",
                    error=str(narrate_error or ""),
                    error_kind=str(narrate_error_kind or "unavailable"),
                    visibility=action_visibility,
                )
                return self._build_view(session, room, profile_id=profile_id)
            else:
                secret_line = str(
                    active_sheet(actor_character).get("secret_line") or ""
                )
                blocked_terms = self._blocked_term_replacements(
                    room.run_sheet_json,
                    state,
                    check_state,
                    active_sheet(actor_character),
                )
                ending_meta = (
                    narrate_context.get("ending")
                    if isinstance(narrate_context.get("ending"), dict)
                    else None
                )
                if ending_meta:
                    # 结局已达成，叙事可以正常点明名字与结局内容，不再做失败线索脱敏。
                    blocked_terms = {}
                narration_text, trailing_hint, guard_issues = (
                    self._postprocess_narration(
                        narration.narration.strip() or "……",
                        run_sheet=room.run_sheet_json,
                        secret_line=secret_line,
                        ending_meta=ending_meta,
                        scene_pressure=narrate_context.get("scene_pressure"),
                        blocked_terms=blocked_terms,
                    )
                )
                known_narrative_text = "\n".join(
                    str(item.get("text") or "")
                    for item in (narrate_context.get("messages") or [])
                    if isinstance(item, dict)
                )
                validation = self.narration_validator.inspect(
                    narration_text,
                    sheet=active_sheet(actor_character),
                    state=state,
                    run_sheet=room.run_sheet_json,
                    clock_min=int(state.get("clock_min", 0)),
                    ending=bool(ending_meta),
                    known_text=known_narrative_text,
                )
                known_clue_issue = self._known_clue_denial_issue(
                    narration_text, room.run_sheet_json, state
                )
                if known_clue_issue is not None:
                    validation.issues.append(known_clue_issue)
                leak_terms, leaked_clue_ids = (
                    self._undiscovered_clue_leak_terms(
                        narration_text, room.run_sheet_json, state
                    )
                )
                if leaked_clue_ids and not ending_meta:
                    validation.issues.append(
                        self._clue_leak_issue(leaked_clue_ids)
                    )
                facts = [
                    str(item.get("text") or "")
                    for item in (narrate_context.get("required_facts") or [])
                    if isinstance(item, dict)
                ]
                semantic_selected = self._semantic_review_selected(
                    session_id, turn_id
                )
                if semantic_selected:
                    semantic = self.semantic_reviewer.review(
                        narration_text, facts=facts, state=state
                    )
                else:
                    semantic = {
                        "status": "skipped",
                        "ok": True,
                        "issues": [],
                        "usage": {},
                        "reason": "sampled_out",
                        "model": "",
                        "latency_ms": 0,
                    }
                semantic_issues = (
                    list(semantic.get("issues") or [])
                    if semantic.get("status") == "ok"
                    else []
                )
                hard = validation.hard or any(
                    issue.get("severity") == "error" for issue in semantic_issues
                )
                revision_meta = {
                    "attempted": False,
                    "applied": False,
                    "issues": [
                        str(issue.get("code") or "")
                        for issue in list(validation.issues) + list(semantic_issues)
                        if isinstance(issue, dict)
                    ],
                }
                if (
                    (validation.issues or semantic_issues)
                    and settings.narration_revise_enabled
                ):
                    revision_meta["attempted"] = True
                    revision_context = dict(narrate_context)
                    revision_context["narration_revision"] = {
                        "draft": narration_text,
                        "issues": [
                            *list(validation.issues),
                            *list(semantic_issues),
                        ],
                    }
                    revised_result, revised_error = self._safe_respond(
                        revision_context, narration_text
                    )
                    revised_raw = revised_result.narration.strip()
                    if not revised_error and revised_raw:
                        (
                            revised_text,
                            revised_trailing,
                            revised_guard_issues,
                        ) = self._postprocess_narration(
                            revised_raw,
                            run_sheet=room.run_sheet_json,
                            secret_line=secret_line,
                            ending_meta=ending_meta,
                            scene_pressure=narrate_context.get("scene_pressure"),
                            blocked_terms=blocked_terms,
                        )
                        revised_validation = self.narration_validator.inspect(
                            revised_text,
                            sheet=active_sheet(actor_character),
                            state=state,
                            run_sheet=room.run_sheet_json,
                            clock_min=int(state.get("clock_min", 0)),
                            ending=bool(ending_meta),
                            known_text=known_narrative_text,
                        )
                        revised_known_issue = self._known_clue_denial_issue(
                            revised_text, room.run_sheet_json, state
                        )
                        if revised_known_issue is not None:
                            revised_validation.issues.append(revised_known_issue)
                        revised_leak_terms, revised_leak_ids = (
                            self._undiscovered_clue_leak_terms(
                                revised_text, room.run_sheet_json, state
                            )
                        )
                        if revised_leak_ids and not ending_meta:
                            revised_validation.issues.append(
                                self._clue_leak_issue(revised_leak_ids)
                            )
                        if semantic_selected:
                            revised_semantic = self.semantic_reviewer.review(
                                revised_text, facts=facts, state=state
                            )
                        else:
                            revised_semantic = {
                                "status": "skipped",
                                "ok": True,
                                "issues": [],
                                "usage": {},
                                "reason": "sampled_out",
                                "model": "",
                                "latency_ms": 0,
                            }
                        revised_semantic_issues = (
                            list(revised_semantic.get("issues") or [])
                            if revised_semantic.get("status") == "ok"
                            else []
                        )
                        revised_hard = revised_validation.hard or any(
                            issue.get("severity") == "error"
                            for issue in revised_semantic_issues
                        )
                        narration_text = revised_text
                        trailing_hint = revised_trailing
                        guard_issues = revised_guard_issues
                        validation = revised_validation
                        semantic = revised_semantic
                        semantic_issues = revised_semantic_issues
                        hard = revised_hard
                        revision_meta["applied"] = not revised_hard
                if hard:
                    # 叙事被安全文本替换时，不把原始叙事里的世界变化/选项落库。
                    world_changes = []
                    action_options = {}
                    if ending_meta:
                        # 结局不能被通用兜底句替换掉，否则玩家看到的是一段
                        # 与结局无关的话；用结局摘要与尾声做确定性收束。
                        narration_text = (
                            "\n\n".join(
                                part
                                for part in (
                                    str(ending_meta.get("summary") or "").strip(),
                                    str(ending_meta.get("epilogue") or "").strip(),
                                )
                                if part
                            )
                            or validation.fallback_text
                        )
                    else:
                        narration_text = validation.fallback_text
                    guard_issues.extend(
                        issue.get("code", "narration.validation")
                        for issue in validation.issues
                    )
                    guard_issues.extend(
                        issue.get("code", "semantic.contradiction")
                        for issue in semantic_issues
                    )
                if not ending_meta:
                    final_leak_terms, final_leak_ids = (
                        self._undiscovered_clue_leak_terms(
                            narration_text, room.run_sheet_json, state
                        )
                    )
                    if final_leak_ids:
                        narration_text = self._redact_undiscovered_clue_terms(
                            narration_text,
                            final_leak_terms,
                            room.run_sheet_json,
                            active_sheet(actor_character),
                        )
                        if "state.undiscovered_clue_leak" not in guard_issues:
                            guard_issues.append("state.undiscovered_clue_leak")
                        if not any(
                            item.get("code") == "state.undiscovered_clue_leak"
                            for item in validation.issues
                        ):
                            validation.issues.append(
                                self._clue_leak_issue(final_leak_ids)
                            )
                validation_payload = {
                    **validation.to_payload(),
                    "semantic": semantic,
                    "revision": revision_meta,
                    "blocked": hard,
                }
                from app.application.semantic_review_platform import (
                    record_semantic_review,
                )

                record_semantic_review(
                    session,
                    room_id=room.id,
                    turn_id=turn_id,
                    semantic=semantic,
                    blocked=bool(hard),
                    revision_applied=bool(revision_meta.get("applied")),
                )
                before_clock = int(state.get("clock_min", 0) or 0)
                state["clock_min"] = before_clock + 1
                self.repo.append_event(
                    session,
                    room,
                    "state.changed",
                    "table",
                    action_visibility,
                    "system",
                    None,
                    {
                        "field": "clock_min",
                        "before": before_clock,
                        "after": before_clock + 1,
                        "reason": "turn_tick",
                        "turn_id": turn_id,
                    },
                    canon=False,
                )
                if ending_meta:
                    # 结局叙事是收束：不再补问句、不再挂待发送提示。
                    narration_text = narration_text.strip()
                    state.pop("pending_hint", None)
                else:
                    # 用户要求每轮公开叙事最后一句都是问句：
                    # 如果模型把问句写在末尾并被拆成 pending_hint，这里把它放回正文，
                    # 避免玩家看到的最后一句话是陈述句。
                    hint_tail = str(trailing_hint or "").rstrip("\"'”’」』）)】] ")
                    if hint_tail.endswith(("？", "?")):
                        narration_text = self.narration_guard.ensure_question(
                            f"{narration_text}\n\n{trailing_hint}"
                        )
                        trailing_hint = None
                    else:
                        narration_text = self.narration_guard.ensure_question(
                            narration_text
                        )
                    if (
                        trailing_hint
                        and previous_node_id
                        and state.get("current_node_id") == previous_node_id
                    ):
                        state["pending_hint"] = {
                            "text": trailing_hint,
                            "node_id": previous_node_id,
                        }
                    else:
                        state.pop("pending_hint", None)
                    self._remember_attempt(
                        state,
                        previous_node_id,
                        text,
                        narration_text,
                        check_state is not None,
                    )
                if ending_meta:
                    state.pop("action_options", None)
                elif action_options.get("options"):
                    state["action_options"] = {
                        **action_options,
                        "turn_id": turn_id,
                    }
                elif choice_meta.get("options"):
                    choice_texts = [
                        item["text"]
                        for item in public_options(choice_meta)
                        if item.get("text")
                    ][:3]
                    state["action_options"] = {
                        "summary": "",
                        "prompt": "",
                        "options": choice_texts,
                        "option_details": [
                            {
                                "label": text_item,
                                "kind": "move",
                                "target": "",
                            }
                            for text_item in choice_texts
                        ],
                        "entities": [],
                        "source": "graph",
                        "turn_id": turn_id,
                    }
                else:
                    state.pop("action_options", None)
                if world_changes:
                    stored_changes = list(state.get("world_changes") or [])
                    for change in world_changes:
                        stored_changes.append(
                            {
                                **change,
                                "world_clock_min": int(
                                    state.get("world_clock_min", 0) or 0
                                ),
                                "turn_id": turn_id,
                            }
                        )
                    state["world_changes"] = stored_changes[-100:]
                self._save_scope_state(session, room, scene_id, state)
                if scene_id == "main":
                    self._advance_main_turn(session, room)
                narrative_event = self.repo.append_event(
                    session,
                    room,
                    "narrative.completed",
                    "table",
                    action_visibility,
                    "ai",
                    None,
                    {
                        "text": narration_text,
                        "check_state": check_state,
                        "check_detail": check_detail,
                        "flagged": guard_issues,
                        "turn_id": turn_id,
                        "progress": progress,
                        "proposed": True,
                        **(
                            {
                                "ending": True,
                                "ending_id": ending_meta.get("id"),
                                "ending_title": ending_meta.get("title"),
                                "ending_kind": ending_meta.get("kind"),
                                "ending_choice": ending_meta.get("choice"),
                            }
                            if ending_meta
                            else {}
                        ),
                    },
                    canon=False,
                )
                for change in world_changes:
                    self.repo.append_event(
                        session,
                        room,
                        "world.change",
                        "table",
                        action_visibility,
                        "ai",
                        None,
                        {
                            **change,
                            "world_clock_min": int(
                                state.get("world_clock_min", 0) or 0
                            ),
                            "turn_id": turn_id,
                        },
                    )
            # 结构化埋点：与叙事事件同事务写入，保证报表可回溯。
            self.analytics.record_interaction(
                session,
                room,
                profile_id=member.profile_id,
                input_type=normalized_input,
                action_text=text,
                selected_option=selected_option,
                selected_index=selected_index,
                node_id=previous_node_id,
                decision_ms=client_elapsed_ms,
                client_decision_ms=client_elapsed_ms,
                edit_count=edit_count,
                response_ms=(time.perf_counter() - started_perf) * 1000,
                narration_seq=narrative_event.seq,
                check_outcome=check_state,
                node_resolved=bool(
                    previous_node_id
                    and state.get("current_node_id") != previous_node_id
                ),
                resolution_source=resolution_source,
                fallback=bool(plan_error or narrate_error),
                llm_calls=usage["calls"],
                prompt_tokens=usage["prompt_tokens"],
                completion_tokens=usage["completion_tokens"],
                total_tokens=usage["total_tokens"],
                turn_id=turn_id,
            )
            resolved_payload = (
                (resolve_result.get("result") or {})
                if resolve_result is not None
                else {}
            )
            outcome = resolved_payload.get("outcome")
            candidates, preconditions = self._routing_snapshot(
                room.run_sheet_json,
                state,
                previous_node_id,
                text,
                outcome,
            )
            secondary_node_logged = any(
                item.get("ok")
                and item.get("tool") in {"ask_player", "open_secret_thread"}
                for item in tool_results
            )
            node_resolved = bool(
                previous_node_id and state.get("current_node_id") != previous_node_id
            )
            rule_intent = classify_intent(
                text,
                input_type=normalized_input,
                planned_tools=plan.tool_calls,
                tool_results=tool_results,
            )
            intent, intent_source = self._resolve_intent_hint(rule_intent, plan)
            if intent_source == "rule" and intent_pre.get("used"):
                # 规划没有自报 hint 时，沿用预分类结果；仍不改变工具可用性。
                intent = IntentResult(
                    label=str(intent_pre.get("label") or "unclassified"),
                    confidence=float(intent_pre.get("confidence") or 0.0),
                    signals=["llm_pre"],
                )
                intent_source = "llm_pre"
            self._remember_intent(session_id, intent, intent_source, text)
            # 提示与快照同事务：先发提示，快照才能记下本次引导策略与次数。
            # 叙事降级的回合没有真实剧情输入，不再追加卡关提示。
            if not narrate_failed and scene_id == "main":
                # 引导仍用规则标签，避免 LLM 自报标签改变行为。
                deviation = self._is_deviation(
                    room, state, text, rule_intent.label, node_resolved
                )
                self._maybe_offer_hint(session, room, deviation=deviation)
            guide_state = dict(room.state_json or {}) if scene_id == "main" else state
            guide_fields = self._guide_fields(guide_state, state.get("current_node_id"))
            replan_info = (
                resolved_payload.get("replan") or {}
                if isinstance(resolved_payload, dict)
                else {}
            )
            replan_mode = str(replan_info.get("mode") or "")
            recovery_node_id = str(replan_info.get("recovery_node_id") or "")
            recovery_cost = (
                replan_info.get("cost")
                if isinstance(replan_info.get("cost"), dict)
                else {}
            )
            keeper_consequence = (
                resolved_payload.get("failure_consequence")
                if isinstance(resolved_payload, dict)
                else None
            )
            narrate_keyframe = (
                narrate_context.get("scene_keyframe")
                if isinstance(narrate_context.get("scene_keyframe"), dict)
                else {}
            )
            keyframe_violations = evaluate_keyframe(
                narrate_keyframe,
                narration_text,
                missing_required_facts=list(
                    (narrate_context.get("context_meta") or {}).get(
                        "required_facts_missing", []
                    )
                    or []
                ),
                ending=bool(ending_meta),
            )
            narrate_ledgers = {
                "characters": narrate_context.get("character_ledger") or {},
                "facts": narrate_context.get("fact_ledger") or {},
                "world": narrate_context.get("world_ledger") or {},
                "foreshadowing": narrate_context.get("foreshadowing_ledger") or {},
            }
            ledger_audit = audit_story_ledgers(
                narrate_ledgers,
                run_sheet=room.run_sheet_json or {},
                state=state,
                narrative=narration_text,
                viewer_profile_id=member.profile_id,
                ending=bool(ending_meta),
            )
            plan_retrieval = (
                plan_context.get("retrieval")
                if isinstance(plan_context.get("retrieval"), dict)
                else {}
            )
            narrate_retrieval = (
                narrate_context.get("retrieval")
                if isinstance(narrate_context.get("retrieval"), dict)
                else {}
            )
            plan_log_id = int(plan_retrieval.get("log_id") or 0)
            narrate_log_id = int(narrate_retrieval.get("log_id") or 0)
            if narrate_log_id and narrate_log_id != plan_log_id:
                try:
                    from app.application.rag_log_service import (
                        update_usage as _update_rag_usage,
                    )
                    from app.application.rag_usage_service import (
                        evaluate_rag_usage as _evaluate_rag_usage,
                    )

                    narrate_items = [
                        item
                        for item in (narrate_retrieval.get("items") or [])
                        if isinstance(item, dict)
                    ]
                    narrate_usage = _evaluate_rag_usage(
                        narrate_items,
                        narration_text,
                        text,
                        defer_semantic=bool(settings.rag_usage_semantic_deferred),
                    )
                    _update_rag_usage(
                        session,
                        narrate_log_id,
                        usage=narrate_usage,
                        items=narrate_items,
                    )
                except Exception:  # noqa: BLE001 - 观测回写不阻断回合
                    pass
            runtime.complete(
                PERSIST,
                artifact={
                    "narrative_event_seq": int(narrative_event.seq or 0),
                    "check_state": check_state,
                    "ending_id": state.get("ending_id"),
                    "clock_min": int(state.get("clock_min", 0) or 0),
                    "guard_issues": list(guard_issues),
                    "fallback": bool(plan_error or narrate_error),
                    "usage": usage,
                    "phase_timings_ms": {
                        **phase_timings,
                        "total_ms": round(
                            (time.perf_counter() - started_perf) * 1000, 1
                        ),
                    },
                },
                metrics={
                    "plan_ms": float(phase_timings.get("plan_ms") or 0.0),
                    "narrate_ms": float(phase_timings.get("narrate_ms") or 0.0),
                    "total_ms": round(
                        (time.perf_counter() - started_perf) * 1000, 1
                    ),
                },
                session=session,
            )
            self.debug_snapshots.record(
                session,
                room,
                turn_id=turn_id,
                player_input=text,
                entry_kind="action",
                intent_label=intent.label,
                intent_source=intent_source,
                intent_confidence=intent.confidence,
                intent_signals=intent.signals,
                intent_alternatives=intent.alternatives,
                current_node=previous_node_id,
                candidate_next_nodes=candidates,
                precondition_status=preconditions,
                routing_decision=(
                    {
                        "next": resolved_payload.get("next"),
                        "outcome": outcome,
                        "auto": bool(resolved_payload.get("auto")),
                        "ending_id": resolved_payload.get("ending_id"),
                        "source": resolution_source or "no_resolution",
                        "replan": bool(replan_info.get("triggered")),
                        "replan_mode": replan_mode or None,
                        "recovery_node_id": recovery_node_id or None,
                    }
                    if resolve_result is not None
                    else {"next": None, "source": "no_resolution"}
                ),
                routing_reason=resolution_source or "no_resolution",
                guide_strategy=guide_fields["strategy"],
                guide_attempt_count=guide_fields["attempt_count"],
                replan_triggered=bool(replan_info.get("triggered")),
                replan_reason=str(replan_info.get("reason") or ""),
                replan_mode=replan_mode,
                recovery_node_id=recovery_node_id,
                recovery_cost=recovery_cost,
                keeper_consequence=keeper_consequence,
                narrative_keyframe=narrate_keyframe,
                keyframe_violations=keyframe_violations,
                ledger_audit=ledger_audit,
                ledger_summary=_ledger_summary(narrate_ledgers),
                rag_retrieval=plan_context.get("retrieval"),
                raw_llm_output={
                    "plan_narration": plan.narration,
                    "plan_tool_calls": plan.tool_calls,
                    "narrate_narration": narration.narration,
                },
                tool_calls=tool_results,
                effect_chain=self._effect_chain_from_tool_results(tool_results),
                a2a_chain=self._a2a_chain_from_tool_results(tool_results),
                scene_pressure=str(narrate_context.get("scene_pressure") or ""),
                choice_options=public_options(choice_meta),
                choice_illusion=bool(choice_meta.get("illusion")),
                required_fact_recall=float(
                    (narrate_context.get("context_meta") or {}).get(
                        "required_fact_recall", 1.0
                    )
                ),
                missing_required_facts=list(
                    (narrate_context.get("context_meta") or {}).get(
                        "required_facts_missing", []
                    )
                ),
                required_fact_sources=dict(
                    (narrate_context.get("context_meta") or {}).get(
                        "required_fact_sources"
                    )
                    or {}
                ),
                clue_source_visibility=dict(
                    (narrate_context.get("context_meta") or {}).get(
                        "clue_source_visibility"
                    )
                    or {}
                ),
                narration_validation=validation_payload,
                final_narrative=narration_text,
                key_node_advanced=node_resolved,
                secondary_node_logged=secondary_node_logged,
                ending_reachability=graph_snapshot(
                    room.run_sheet_json, state.get("current_node_id"), state
                ),
                extra={
                    "check_state": check_state,
                    "check_detail": check_detail,
                    "fallback": bool(plan_error or narrate_error),
                    "phase_timings_ms": {
                        **phase_timings,
                        "total_ms": round(
                            (time.perf_counter() - started_perf) * 1000, 1
                        ),
                    },
                    "plan_retry": plan_retry,
                    "intent_pre": intent_pre,
                    "intent_cache": intent_cache,
                    "usage": usage,
                    "guard_issues": guard_issues,
                    "progress": progress,
                    "guide": guide_fields["extra"],
                    "replan": replan_info,
                    "prompt_sections": {
                        "plan": plan_prompt_sections,
                        "narrate": narrate_prompt_sections,
                    },
                    "rag_log_ids": [
                        log_id
                        for log_id in (plan_log_id, narrate_log_id)
                        if log_id
                    ],
                    "agent_runtime": runtime.summary(),
                },
            )
            if guard_issues:
                self.repo.append_event(
                    session,
                    room,
                    "narration.flagged",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "phase": "action",
                        "issues": guard_issues,
                        "validation": validation_payload,
                    },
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
                        "error_kind": (plan.meta or {}).get("error_kind")
                        or (narration.meta or {}).get("error_kind"),
                    },
                )
            if scene_id == "main":
                self.memory_service.maybe_summarize(session, room)
                self.story_memory_service.update_room_memory(
                    session, room, turn_id=turn_id
                )
            if room.status == "ended":
                if room.ended_at is None:
                    room.ended_at = utcnow()
                self.memory_service.archive_room(session, room)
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
            if target in {"ended", "cancelled"}:
                ruleset, _pack = self._resolve_room_ruleset(session, room)
                self.item_settlement.settle(session, room, ruleset)
                if target == "ended":
                    self.adventure_settlement.settle(session, room, ruleset)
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
            if target == "ended":
                self.memory_service.archive_room(session, room)
            return self._build_view(session, room, profile_id=profile_id)

    def recall(self, session_id: int, query: str) -> dict:
        """玩家视角的过去对话检索；不返回 DM 频道与秘密事件。"""
        query = query.strip()
        if not query:
            raise GameError("EMPTY_QUERY", "检索内容不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            retrieval = self.retrieval_service.retrieve(
                session, room, query, scope="player"
            )
            private_terms = self.context_service._private_terms(session, room)
            retrieval = self.context_service._redact_retrieval(
                retrieval, private_terms
            )
            try:
                from app.application.rag_log_service import record_rag_log

                log_id = record_rag_log(
                    session,
                    room=room,
                    phase="recall",
                    scope="player",
                    query=query,
                    retrieval=retrieval,
                    private_terms=private_terms,
                    prompt_section="player_recall",
                )
                if log_id is not None:
                    retrieval = {**retrieval, "log_id": log_id}
            except Exception:  # noqa: BLE001 - 观测日志失败不影响玩家检索
                pass
            return retrieval

    @_serialized_room_action
    def answer_question(
        self,
        session_id: int,
        profile_id: int,
        question_id: str,
        answer: str,
        *,
        input_type: str = "free_text",
        selected_index: int | None = None,
        client_elapsed_ms: int | None = None,
        edit_count: int = 0,
    ) -> SessionView:
        """回答 AI 的次要节点问题；决定只落隐藏事件，不进入公开叙事。"""
        answer = answer.strip()
        if not answer:
            raise GameError("EMPTY_ANSWER", "回答不能为空", 422)
        started_perf = time.perf_counter()
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            state = dict(room.state_json or {})
            pending = state.get("pending_question")
            if (
                not isinstance(pending, dict)
                or str(pending.get("id")) != question_id
                or int(pending.get("member_id") or 0) != member.id
            ):
                raise GameError("QUESTION_NOT_PENDING", "这个问题已失效或不属于你", 409)
            options = [
                str(option).strip()
                for option in (pending.get("options") or [])
                if str(option).strip()
            ]
            # 前端点选会显式带 selected_index；旧调用/手输时按文本精确匹配推断。
            # 前端会额外展示“建议：xxx”项，序号可能和服务端选项错位，因此要校验。
            chosen_index = selected_index
            if (
                chosen_index is None
                or chosen_index < 0
                or chosen_index >= len(options)
                or options[chosen_index] != answer
            ):
                chosen_index = options.index(answer) if answer in options else None
            resolved_input = (
                "option"
                if input_type == "option" or chosen_index is not None
                else "free_text"
            )
            state.pop("pending_question", None)
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "question.answered",
                "dm",
                "dm",
                "player",
                member.id,
                {
                    "question_id": question_id,
                    "question": pending.get("question", ""),
                    "answer": answer,
                    "member_id": member.id,
                    "turn_id": pending.get("turn_id", ""),
                    "input_type": resolved_input,
                    "edit_count": int(edit_count or 0),
                    "client_elapsed_ms": client_elapsed_ms,
                },
                canon=True,
            )
            self.repo.append_event(
                session,
                room,
                "system.message",
                "table",
                f"player:{profile_id}",
                "system",
                None,
                {"text": f"已记录你的选择：{answer}"},
            )
            # 点选：选项原文进 selected_option；手输：原文进 action_text。
            self.analytics.record_interaction(
                session,
                room,
                profile_id=profile_id,
                input_type=resolved_input,
                action_text=answer if resolved_input == "free_text" else "",
                options=options,
                selected_option=answer if resolved_input == "option" else "",
                selected_index=chosen_index,
                source_id=question_id,
                node_id=pending.get("node_id"),
                decision_ms=_elapsed_ms(pending.get("asked_at")),
                client_decision_ms=client_elapsed_ms,
                edit_count=edit_count,
                response_ms=(time.perf_counter() - started_perf) * 1000,
                turn_id=pending.get("turn_id") or None,
            )
            current_node = str(state.get("current_node_id") or "")
            intent = classify_intent(
                answer,
                input_type=resolved_input,
            )
            guide_fields = self._guide_fields(room.state_json, current_node)
            self.debug_snapshots.record(
                session,
                room,
                turn_id=str(pending.get("turn_id") or secrets.token_hex(6)),
                player_input=answer,
                entry_kind="question_answer",
                intent_label=intent.label,
                intent_source="rule",
                intent_confidence=intent.confidence,
                intent_signals=intent.signals,
                intent_alternatives=intent.alternatives,
                current_node=current_node,
                routing_decision={"next": None, "source": "question_answer"},
                routing_reason="question_answer",
                guide_strategy=guide_fields["strategy"],
                guide_attempt_count=guide_fields["attempt_count"],
                final_narrative="",
                secondary_node_logged=True,
                ending_reachability=graph_snapshot(
                    room.run_sheet_json, current_node, room.state_json
                ),
                extra={
                    "question_id": question_id,
                    "input_type": resolved_input,
                    "selected_index": chosen_index,
                    "guide": guide_fields["extra"],
                },
            )
            return self._build_view(session, room, profile_id=profile_id)

    def submit_feedback(
        self,
        session_id: int,
        profile_id: int,
        target_type: str,
        target_id: str,
        dimension: str,
        score: int,
        comment: str = "",
    ) -> dict:
        """赛后反馈：房间/节点/检定三个层次，按维度 1–5 分。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status not in {"playing", "ended"}:
                raise GameError(
                    "FEEDBACK_UNAVAILABLE", "对局尚未开始或已取消，不能反馈", 409
                )
            self._select_member(session, room, profile_id)
            row, candidates = self.analytics.submit_feedback(
                session,
                room,
                profile_id=profile_id,
                target_type=target_type,
                target_id=target_id,
                dimension=dimension,
                score=score,
                comment=comment,
            )
            session.flush()
            return {
                "id": row.id,
                "room_id": room.id,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "dimension": row.dimension,
                "score": row.score,
                "experience_candidates": candidates,
                "recorded": True,
            }

    def submit_agent_message_feedback(
        self,
        *,
        profile_id: int,
        room_id: int | None = None,
        agent_type: str = "host_agent",
        message_id: str = "",
        rating: str = "up",
        comment: str = "",
        reason_tags: list[str] | None = None,
    ) -> dict:
        """记录单条 Agent 输出反馈；不写入游戏事件流。

        默认归因对局主持 Agent；旧 kp_agent 作为 host_agent 兼容别名归一存储。
        """
        agent_type = normalize_feedback_agent_type(agent_type)
        with db_session() as session:
            profile = self.repo.get_profile(session, int(profile_id))
            if profile is None:
                raise GameError("PROFILE_NOT_FOUND", "档案不存在", 404)
            room_ref_id = 0
            if room_id is not None:
                room = self._require_room(session, int(room_id))
                if room.status == "cancelled":
                    raise GameError(
                        "FEEDBACK_UNAVAILABLE", "房间已取消，不能反馈", 409
                    )
                self._select_member(session, room, int(profile_id))
                room_ref_id = room.id
            row, candidates = self.analytics.submit_agent_feedback(
                session,
                profile_id=int(profile_id),
                room_id=room_ref_id,
                agent_type=agent_type,
                message_id=message_id,
                rating=rating,
                comment=comment,
                reason_tags=reason_tags,
            )
            session.flush()
            decoded = decode_agent_feedback_comment(row.comment)
            return {
                "id": row.id,
                "room_id": row.room_id,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "dimension": row.dimension,
                "score": row.score,
                "agent_type": agent_type,
                "message_id": message_id,
                "rating": rating,
                "comment": row.comment,
                "note": decoded["note"],
                "reason_tags": decoded["reason_tags"],
                "experience_candidates": candidates,
                "recorded": True,
            }

    def analytics_summary(self, session_id: int, profile_id: int | None) -> dict:
        """房主视角的量化概览；不含任何玩家原文或暗线内容。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            return self.analytics.summarize(session, room)

    def list_turn_snapshots(
        self,
        session_id: int,
        profile_id: int | None,
        *,
        turn_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        """房主查看单回合调试快照；只读，不改变对局。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            return self.debug_snapshots.list(
                session, room.id, turn_id=turn_id, limit=limit
            )

    def list_feedback(self, session_id: int, profile_id: int | None) -> list[dict]:
        """房主查看赛后反馈明细；与聚合概览互补。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            return self.analytics.list_feedback(session, room)

    def diagnose_room(
        self,
        session_id: int,
        profile_id: int | None,
        *,
        limit: int = 100,
    ) -> dict:
        """房主只读诊断：基于 TurnSnapshot 输出路由/引导/RAG/一致性/图结构结论。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            snapshots = self.debug_snapshots.list(
                session, room.id, limit=max(1, min(limit, 500))
            )
            config = agent_config_for_room(room)
            report = diagnose_snapshots(
                snapshots,
                room_id=room.id,
                ruleset_mode=config.mode,
                guide_threshold=settings.guide_hint_exhausted_threshold,
                events=self.repo.list_events(session, room.id),
                room_state=dict(room.state_json or {}),
            )
            run_sheet = dict(room.run_sheet_json or {})
            narrative_quality = self._narrative_quality_preflight(room, run_sheet)
            report["hard_gates"] = aggregate_gates(
                blueprint=run_sheet.get("blueprint"),
                run_sheet=run_sheet,
                snapshots=snapshots,
                narrative_quality=narrative_quality,
            )
            return report

    def agent_config(self, session_id: int, profile_id: int | None) -> dict:
        """当前房间的显式 Agent 配置：prompt、规则、内容包与工具目录。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            config = agent_config_for_room(room)
            data = config.describe(ruleset, pack)
            data.update(
                {
                    "room_id": room.id,
                    "ruleset_version": room.ruleset_version
                    or ruleset.descriptor.version,
                    "content_pack_id": room.content_pack_id,
                    "module_id": room.module_id,
                    "dm_mode": bool(room.dm_mode),
                    "worker_mode": settings.agent_worker_mode,
                }
            )
            return data

    def reply_secret_thread(
        self, session_id: int, profile_id: int, thread_id: str, answer: str
    ) -> SessionView:
        started_perf = time.perf_counter()
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            thread = session.scalar(
                select(SecretThread).where(
                    SecretThread.room_id == room.id,
                    SecretThread.public_id == thread_id,
                )
            )
            options = list(thread.options_json or []) if thread else []
            selected_index = options.index(answer) if answer in options else None
            shown_at = (
                (thread.updated_at or thread.created_at).isoformat()
                if thread and (thread.updated_at or thread.created_at)
                else None
            )
            if settings.llm_provider != "mock" and settings.deepseek_api_key:
                # 真实模型：后台线程处理，玩家私聊不必阻塞公开频道。
                self.tools.secret_threads.enqueue_reply(thread_id, answer, session)
            else:
                self.tools.secret_threads.reply(
                    session, room, member, thread_id, answer
                )
            # 隐私边界：暗线只记元数据与序号，不落选项原文和回答原文。
            self.analytics.record_interaction(
                session,
                room,
                profile_id=profile_id,
                input_type="secret_reply",
                selected_index=selected_index,
                source_id=thread_id,
                node_id=str((room.state_json or {}).get("current_node_id") or ""),
                decision_ms=_elapsed_ms(shown_at),
                response_ms=(time.perf_counter() - started_perf) * 1000,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def story_chat(
        self, session_id: int, profile_id: int, messages: list[dict]
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            result = self.story_prep.chat(room, profile_id, messages)
            user_messages = [
                str(message.get("content") or "").strip()
                for message in messages
                if message.get("role") == "user"
                and str(message.get("content") or "").strip()
            ]
            if user_messages:
                # 采样真人 GM 对故事筹备稿的修改次数；只记计数不复制原文到账本。
                self.repo.append_event(
                    session,
                    room,
                    "story.prep.updated",
                    "dm",
                    "dm",
                    "system",
                    profile_id,
                    {
                        "message_count": len(user_messages),
                        "note_length": len(user_messages[-1]),
                        "brief_notes_count": len(
                            ((result.get("brief") or {}).get("notes") or [])
                        ),
                    },
                    canon=False,
                )
            return result

    def blueprint_view(self, session_id: int, profile_id: int) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.view(room, profile_id)

    def update_blueprint_stage(
        self,
        session_id: int,
        profile_id: int,
        stage: str,
        content: dict,
        *,
        note: str = "",
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.update_stage(
                session, room, profile_id, stage, content, note=note
            )

    def approve_blueprint_stage(
        self, session_id: int, profile_id: int, stage: str, *, note: str = ""
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.approve_stage(
                session, room, profile_id, stage, note=note
            )

    def reject_blueprint_stage(
        self, session_id: int, profile_id: int, stage: str, *, note: str = ""
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.reject_stage(
                session, room, profile_id, stage, note=note
            )

    def approve_blueprint(
        self, session_id: int, profile_id: int, *, lock: bool = False
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.approve(
                session, room, profile_id, lock=lock
            )

    def lock_blueprint(self, session_id: int, profile_id: int) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_blueprint.lock(session, room, profile_id)

    def longform_view(self, session_id: int, profile_id: int) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_longform.view(room, profile_id)

    def start_longform(
        self, session_id: int, profile_id: int, *, title: str = ""
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_longform.start(
                session, room, profile_id, title=title
            )

    def record_longform_stage(
        self,
        session_id: int,
        profile_id: int,
        stage: str,
        content: dict,
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_longform.record_stage(
                session, room, profile_id, stage, content
            )

    def approve_longform_stage(
        self, session_id: int, profile_id: int, stage: str, *, note: str = ""
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_longform.approve_stage(
                session, room, profile_id, stage, note=note
            )

    def reject_longform_stage(
        self, session_id: int, profile_id: int, stage: str, *, note: str = ""
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            return self.story_longform.reject_stage(
                session, room, profile_id, stage, note=note
            )

    def publish_gm_room(
        self, session_id: int, profile_id: int, brief: dict | None = None
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            if should_skip_story_prep(
                getattr(room, "story_source", None)
                or ((room.state_json or {}).get("story_source") if isinstance(room.state_json, dict) else None),
                bool(room.dm_mode),
            ):
                raise GameError(
                    "STORY_PREP_DISABLED",
                    "预设故事由房主主持时不走故事筹备阶段",
                    409,
                )
            if room.status != "lobby":
                raise GameError("ROOM_STATE_INVALID", "房间已经发布", 409)
            state = dict(room.state_json or {})
            provided_brief = brief if isinstance(brief, dict) else {}
            baseline_brief = self.story_prep.brief(room)
            brief_edited = bool(provided_brief) and (
                str(provided_brief.get("synopsis") or "")
                != str(baseline_brief.get("synopsis") or "")
                or str(provided_brief.get("title") or "")
                != str(baseline_brief.get("title") or "")
                or list(provided_brief.get("notes") or [])
                != list(baseline_brief.get("notes") or [])
                or bool(provided_brief.get("notes"))
            )
            state["story_brief"] = provided_brief or state.get("story_brief") or {}
            state["story_brief_edited"] = bool(
                state.get("story_brief_edited") or brief_edited
            )
            state["published"] = True
            room.visibility = str(
                state.get("target_visibility") or room.visibility or "public"
            )
            synopsis_text = ""
            if not state.get("prep_synopsis_sent"):
                synopsis_text = prep_synopsis_text(
                    room.run_sheet_json or {}, state, fallback_title=room.title
                )
                if synopsis_text:
                    state["prep_synopsis_sent"] = True
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.published",
                "table",
                "table",
                "system",
                None,
                {
                    "title": room.title,
                    "visibility": room.visibility,
                    "story_brief_edited": brief_edited,
                    "story_brief_note_count": len(provided_brief.get("notes") or []),
                },
            )
            if synopsis_text:
                master_label = master_label_for_ruleset(room.ruleset_id)
                self.repo.append_event(
                    session,
                    room,
                    "room.chat",
                    "table",
                    "table",
                    "system",
                    None,
                    {
                        "text": synopsis_text,
                        "author_name": f"{master_label}（故事主持）",
                        "ai": False,
                        "from": "host_agent",
                        "phase": "prep_synopsis",
                    },
                )
            return self._build_view(session, room, profile_id=profile_id)

    def ai_player_action(
        self,
        session_id: int,
        host_profile_id: int | None,
        *,
        member_id: int | None = None,
    ) -> dict[str, Any]:
        """让一个 AI 玩家基于公开场景生成并执行一次行动。"""
        self.ensure_ai_introductions(session_id)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            if host_profile_id is not None:
                self._require_host(room, host_profile_id)
            members = [
                member
                for member in self.repo.list_members(session, room.id)
                if member.is_ai
            ]
            if not members:
                raise GameError("AI_MEMBER_NOT_FOUND", "房间里没有 AI 玩家", 404)
            if member_id is not None:
                member = next(
                    (item for item in members if item.id == int(member_id)), None
                )
                if member is None:
                    raise GameError("AI_MEMBER_NOT_FOUND", "找不到该 AI 玩家", 404)
            else:
                state = dict(room.state_json or {})
                cursor = int(state.get("ai_action_cursor", 0) or 0)
                member = members[cursor % len(members)]
                state["ai_action_cursor"] = cursor + 1
                self.repo.update_state(session, room, state)
            character = active_sheet(self._member_character(session, room, member))
            run_sheet = room.run_sheet_json or {}
            state = dict(room.state_json or {})
            current_node_id = str(state.get("current_node_id") or "")
            node = next(
                (
                    item
                    for item in run_sheet.get("key_nodes", [])
                    if item.get("id") == current_node_id
                ),
                None,
            )
            node_info = None
            if node is not None:
                node_info = {
                    **node,
                    "beats_done": int(
                        (state.get("node_beats") or {}).get(current_node_id, 0) or 0
                    ),
                    "beats_required": max(1, int(node.get("beats_required") or 1)),
                }
            recent = [
                message.text
                for message in self.repo.list_messages(session, room.id)
                if message.kind == "narration"
            ][-3:]
            room_title = room.title
            premise = str(run_sheet.get("premise") or "")
            member_name = str(character.get("name") or "AI")
            companions: list[str] = []
            for other_member in self.repo.list_members(session, room.id):
                if other_member.id == member.id:
                    continue
                other_character = self.repo.get_room_character_for_member(
                    session, room.id, other_member.id
                )
                if other_character is not None:
                    other_name = str(active_sheet(other_character).get("name") or "")
                    if other_name:
                        companions.append(other_name)
        turn = self.ai_players.choose_turn(
            room_title=room_title,
            premise=premise,
            node=node_info,
            character=character,
            recent=recent,
            companions=companions,
        )
        action = turn["action"]
        discussion = str(turn.get("discussion") or "").strip()
        # 不做投票；一次故事输出只由一名 AI 以角色口吻提出一个提议。
        secret = str(character.get("secret_line") or "").strip()
        if secret:
            action = action.replace(secret, "……")
            discussion = discussion.replace(secret, "……")
        # 讨论与提议合并成一条消息：每名相关 AI 每次叙事只说一遍。
        proposal_text = (
            f"{discussion[:120]}\n提议：{action}" if discussion else f"提议：{action}"
        )
        # 铁律：AI 只能在讨论区提出提议；不执行、不替玩家决定。
        # 每个 AI 在每次对局主持 Agent 输出后最多提议一次。
        proposal_id = secrets.token_hex(6)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            state = dict(room.state_json or {})
            last_narrative = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "narrative.completed",
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            narrative_seq = int(last_narrative.seq) if last_narrative else 0
            existing = session.scalars(
                select(Event).where(
                    Event.room_id == room.id,
                    Event.type == "room.chat",
                    Event.seq > narrative_seq,
                )
            ).all()
            if any(
                (event.payload_json or {}).get("proposal_id")
                and int((event.payload_json or {}).get("proposal_member_id") or 0)
                == member.id
                for event in existing
            ):
                return {
                    "member_id": member.id,
                    "member_name": member_name,
                    "discussion": "",
                    "action": "",
                    "proposal_id": None,
                    "status": "already_proposed",
                }
            proposed_map = dict(state.get("ai_proposal_seq") or {})
            if int(proposed_map.get(str(member.id), -1) or -1) == narrative_seq:
                # 本轮对局主持 Agent 输出后已经提议过，不重复生成。
                return {
                    "member_id": member.id,
                    "member_name": member_name,
                    "discussion": "",
                    "action": "",
                    "proposal_id": None,
                    "status": "already_proposed",
                }
            proposed_map[str(member.id)] = narrative_seq
            state["ai_proposal_seq"] = proposed_map
            proposals = dict(state.get("ai_proposals") or {})
            proposals[proposal_id] = {
                "proposal_id": proposal_id,
                "member_id": member.id,
                "member_name": member_name,
                "action": action,
                "status": "proposed",
                "narrative_seq": narrative_seq,
                "created_at": utcnow().isoformat(),
            }
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "ai",
                member.id,
                {
                    "text": proposal_text,
                    "author_name": member_name,
                    "ai": True,
                    "proposal_id": proposal_id,
                    "proposal_action": action,
                    "proposal_status": "proposed",
                    "proposal_member_id": member.id,
                    "narrative_seq": narrative_seq,
                },
            )
        return {
            "member_id": member.id,
            "member_name": member_name,
            "discussion": discussion,
            "action": action,
            "proposal_id": proposal_id,
            "status": "proposed",
        }

    def accept_ai_proposal(
        self, session_id: int, profile_id: int, proposal_id: str
    ) -> SessionView:
        """房主采纳 AI 提议：由引擎执行该 AI 的行动并推进回合。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            state = dict(room.state_json or {})
            proposals = dict(state.get("ai_proposals") or {})
            raw_proposal = proposals.get(proposal_id)
            if (
                not isinstance(raw_proposal, dict)
                or raw_proposal.get("status") not in {"pending", "proposed"}
            ):
                raise GameError("PROPOSAL_NOT_FOUND", "提议不存在或已处理", 404)
            # 必须复制后再改状态，避免原地修改 JSON 列里的嵌套 dict
            # 导致 SQLAlchemy 检测不到变化而无法落库。
            proposal = copy.deepcopy(raw_proposal)
            member_id = int(proposal.get("member_id") or 0)
            proposal["status"] = "accepted"
            proposals[proposal_id] = proposal
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "system",
                None,
                {
                    "text": f"✅ 房主采纳了 {proposal.get('member_name')} 的提议。",
                    "ai": False,
                    "system": True,
                    "proposal_id": proposal_id,
                    "proposal_status": "accepted",
                    "proposal_member_id": member_id,
                },
            )
        view = self.act(
            session_id,
            str(proposal.get("action") or ""),
            profile_id=None,
            member_id=member_id,
            visibility="table",
        )
        return view

    def reject_ai_proposal(
        self, session_id: int, profile_id: int, proposal_id: str
    ) -> SessionView:
        """房主跳过 AI 提议：不执行行动，直接推进回合。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            state = dict(room.state_json or {})
            proposals = dict(state.get("ai_proposals") or {})
            raw_proposal = proposals.get(proposal_id)
            if (
                not isinstance(raw_proposal, dict)
                or raw_proposal.get("status") not in {"pending", "proposed"}
            ):
                raise GameError("PROPOSAL_NOT_FOUND", "提议不存在或已处理", 404)
            proposal = copy.deepcopy(raw_proposal)
            proposal["status"] = "rejected"
            proposals[proposal_id] = proposal
            state["ai_proposals"] = proposals
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "system",
                None,
                {
                    "text": f"⏭ 房主跳过了 {proposal.get('member_name')} 的提议。",
                    "ai": False,
                    "system": True,
                    "proposal_id": proposal_id,
                    "proposal_status": "rejected",
                    "proposal_member_id": int(proposal.get("member_id") or 0),
                },
            )
            return self._build_view(session, room, profile_id=profile_id)

    def room_settings(self, session_id: int, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if self.repo.get_member_by_profile(session, room.id, profile_id) is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            settings = dict((room.state_json or {}).get("settings") or {})
            from app.domain.story_chain import story_chain_policy

            policy = story_chain_policy(room)
            return {
                "ai_auto_proposal": settings.get("ai_auto_proposal", True) is not False,
                "gm_approval_enabled": settings.get("gm_approval_enabled", False) is True,
                "story_chain_enabled": policy["story_chain_enabled"],
                "story_chain_allowed": policy["story_chain_allowed"],
                "story_chain_can_enable": policy["story_chain_can_enable"],
                "story_chain_disabled_code": policy["story_chain_disabled_code"],
                "story_chain_disabled_reason": policy["story_chain_disabled_reason"],
                "roleplay_experiment_enabled": policy["roleplay_experiment_enabled"],
                "roleplay_experiment_warning": policy["roleplay_experiment_warning"],
                "temporary_branch_enabled": policy["temporary_branch_enabled"],
                "temporary_branch_allowed": policy["temporary_branch_allowed"],
                "temporary_branch_disabled_reason": policy[
                    "temporary_branch_disabled_reason"
                ],
                "play_mode": policy["play_mode"],
                "story_source": policy["story_source"],
            }

    def update_room_settings(
        self, session_id: int, profile_id: int, values: dict[str, Any]
    ) -> dict[str, Any]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            state = dict(room.state_json or {})
            settings = dict(state.get("settings") or {})
            if "ai_auto_proposal" in values:
                settings["ai_auto_proposal"] = bool(values["ai_auto_proposal"])
            if "gm_approval_enabled" in values:
                settings["gm_approval_enabled"] = bool(values["gm_approval_enabled"])
            source = str(
                state.get("story_source")
                or getattr(room, "story_source", "")
                or "preset"
            )
            if "story_chain_enabled" in values:
                desired = bool(values["story_chain_enabled"])
                from app.domain.story_chain import (
                    STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE,
                    ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE,
                    story_chain_policy,
                )

                base_state = {
                    **state,
                    "story_source": source,
                    "settings": {**settings},
                }
                can_enable = bool(
                    story_chain_policy(base_state).get("story_chain_can_enable")
                )
                if desired and not can_enable:
                    raise GameError(
                        STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE,
                        ROLEPLAY_NEW_CHAIN_DISABLED_MESSAGE,
                        409,
                    )
                settings["story_chain_enabled"] = desired
            if "temporary_branch_enabled" in values:
                settings["temporary_branch_enabled"] = bool(
                    values["temporary_branch_enabled"]
                )
            state["settings"] = settings
            self.repo.update_state(session, room, state)
            from app.domain.story_chain import story_chain_policy

            policy = story_chain_policy(
                {**state, "story_source": source}
            )
            return {
                "ai_auto_proposal": settings.get("ai_auto_proposal", True) is not False,
                "gm_approval_enabled": settings.get("gm_approval_enabled", False) is True,
                "story_chain_enabled": policy["story_chain_enabled"],
                "story_chain_allowed": policy["story_chain_allowed"],
                "story_chain_can_enable": policy["story_chain_can_enable"],
                "story_chain_disabled_code": policy["story_chain_disabled_code"],
                "story_chain_disabled_reason": policy["story_chain_disabled_reason"],
                "roleplay_experiment_enabled": policy["roleplay_experiment_enabled"],
                "roleplay_experiment_warning": policy["roleplay_experiment_warning"],
                "temporary_branch_enabled": policy["temporary_branch_enabled"],
                "temporary_branch_allowed": policy["temporary_branch_allowed"],
                "temporary_branch_disabled_reason": policy[
                    "temporary_branch_disabled_reason"
                ],
                "play_mode": policy["play_mode"],
                "story_source": policy["story_source"],
            }

    def list_gm_approvals(self, session_id: int, profile_id: int) -> list[dict[str, Any]]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            pending = (room.state_json or {}).get("pending_gm_approval")
            return [pending] if isinstance(pending, dict) and pending.get("id") else []

    def approve_gm_approval(
        self,
        session_id: int,
        profile_id: int,
        approval_id: str,
        text: str | None = None,
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            state = dict(room.state_json or {})
            pending = state.get("pending_gm_approval")
            if (
                not isinstance(pending, dict)
                or str(pending.get("id") or "") != approval_id
            ):
                raise GameError("GM_APPROVAL_NOT_FOUND", "待审批行动不存在", 404)
            state.pop("pending_gm_approval", None)
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "gm.approval.approved",
                "dm",
                "dm",
                "system",
                None,
                {
                    "approval_id": approval_id,
                    "profile_id": pending.get("profile_id"),
                    "text": text if text is not None else pending.get("text"),
                },
                canon=True,
            )
        final_text = str(text if text is not None else pending.get("text") or "").strip()
        target_profile = pending.get("profile_id")
        if not final_text or not target_profile:
            raise GameError("GM_APPROVAL_INVALID", "审批行动内容为空", 422)
        return self.act(
            session_id,
            final_text,
            profile_id=int(target_profile),
            input_type=str(pending.get("input_type") or "free_text"),
            visibility=str(pending.get("visibility") or "table"),
            scene_id=pending.get("scene_id"),
            skip_gm_approval=True,
        )

    def reject_gm_approval(
        self,
        session_id: int,
        profile_id: int,
        approval_id: str,
        reason: str = "",
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            state = dict(room.state_json or {})
            pending = state.get("pending_gm_approval")
            if (
                not isinstance(pending, dict)
                or str(pending.get("id") or "") != approval_id
            ):
                raise GameError("GM_APPROVAL_NOT_FOUND", "待审批行动不存在", 404)
            state.pop("pending_gm_approval", None)
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "gm.approval.rejected",
                "dm",
                "dm",
                "system",
                None,
                {
                    "approval_id": approval_id,
                    "profile_id": pending.get("profile_id"),
                    "reason": str(reason or "")[:200],
                },
                canon=True,
            )
            self.repo.append_event(
                session,
                room,
                "system.message",
                "system",
                "table",
                "system",
                None,
                {
                    "text": f"{master_label_for_ruleset(room.ruleset_id)}暂未采纳这次行动，请重新描述你的行动。",
                },
            )
            return self._build_view(session, room, profile_id=profile_id)

    def swipe_last_narration(
        self,
        session_id: int,
        profile_id: int,
        instruction: str = "",
    ) -> SessionView:
        """为最近一回合生成正文变体（Swipe）；不改变已结算状态。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if room.status not in {"playing", "paused", "ended"}:
                raise GameError("ROOM_STATE_INVALID", "当前状态不能重写叙事", 409)
            latest = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "narrative.completed",
                    Event.visibility == "table",
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            if latest is None:
                raise GameError("NARRATION_NOT_FOUND", "没有可重写的叙事", 404)
            latest_seq = int(latest.seq)
            latest_event_id = int(latest.id)
            newer_action = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "action.declared",
                    Event.seq > latest.seq,
                )
                .limit(1)
            )
            if newer_action is not None:
                raise GameError(
                    "SWIPE_NOT_LATEST",
                    "只能重写最近一回合的叙事；后续已有新行动",
                    409,
                )
            last_action = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "action.declared",
                    Event.seq < latest.seq,
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            last_action_payload = (
                dict(last_action.payload_json or {}) if last_action is not None else {}
            )
            action_text = str(last_action_payload.get("text") or "")
            payload = dict(latest.payload_json or {})
            base_text = str(payload.get("text") or "")
            is_ending = bool(payload.get("ending"))
            ruleset, pack = self._resolve_room_ruleset(session, room)
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            swipe_context = self.context_service.build(
                session,
                room,
                "action",
                action_text,
                ruleset=ruleset,
                pack=pack,
                phase="narrate",
                actor_character=room_character,
                viewer_profile_id=profile_id,
                turn_id=str(payload.get("turn_id") or ""),
            )
            swipe_context["narration_swipe"] = {
                "base": base_text,
                "action": action_text,
                "instruction": instruction,
            }
            secret_line = str(
                active_sheet(room_character).get("secret_line") or ""
            ) if room_character else ""
            run_sheet = room.run_sheet_json or {}
            state = dict(room.state_json or {})
        result, error = self._safe_respond(swipe_context, base_text)
        if error or not result.narration.strip():
            raise GameError("NARRATION_SWIPE_FAILED", "叙事换写失败", 503)
        text, trailing_hint, guard_issues = self._postprocess_narration(
            result.narration.strip(),
            run_sheet=run_sheet,
            secret_line=secret_line,
            ending_meta={"summary": ""} if is_ending else None,
            scene_pressure=swipe_context.get("scene_pressure"),
        )
        known_swipe_text = "\n".join(
            str(item.get("text") or "")
            for item in (swipe_context.get("messages") or [])
            if isinstance(item, dict)
        )
        validation = self.narration_validator.inspect(
            text,
            sheet=active_sheet(room_character) if room_character else {},
            state=state,
            run_sheet=run_sheet,
            clock_min=int(state.get("clock_min", 0)),
            ending=bool(is_ending),
            known_text=known_swipe_text,
        )
        if validation.hard:
            raise GameError(
                "NARRATION_SWIPE_INVALID",
                "; ".join(str(issue.get("detail")) for issue in validation.issues[:2]),
                422,
            )
        if is_ending:
            text = text.strip()
        elif trailing_hint and str(trailing_hint).rstrip().endswith(("？", "?")):
            text = self.narration_guard.ensure_question(f"{text}\n\n{trailing_hint}")
        elif not text.rstrip().endswith(("？", "?")):
            text = self.narration_guard.ensure_question(text)
        with db_session() as session:
            room = self._require_room(session, session_id)
            latest = session.get(Event, latest_event_id)
            if latest is None:
                raise GameError("NARRATION_NOT_FOUND", "没有可重写的叙事", 404)
            payload = dict(latest.payload_json or {})
            variants = list(payload.get("variants") or [])
            state_version = str(payload.get("turn_id") or "")
            if not variants:
                variants.append(
                    {
                        "id": "v0",
                        "text": base_text,
                        "state_version": state_version,
                    }
                )
            variant_id = f"v{len(variants)}"
            variants.append(
                {
                    "id": variant_id,
                    "text": text,
                    "state_version": state_version,
                }
            )
            payload["variants"] = variants
            payload["selected_variant_id"] = variant_id
            payload["text"] = text
            payload["flagged"] = sorted(
                set(payload.get("flagged") or []) | set(guard_issues)
            )
            latest.payload_json = payload
            session.add(latest)
            self.repo.append_event(
                session,
                room,
                "narration.swiped",
                "dm",
                "dm",
                "ai",
                None,
                {
                    "narrative_seq": latest_seq,
                    "variant_id": variant_id,
                    "turn_id": state_version,
                },
                canon=False,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def _room_checkpoint_snapshot(self, session: Session, room: Room) -> dict[str, Any]:
        scene = self.repo.get_scene(session, room.id)
        characters = []
        for row in session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all():
            characters.append(
                {
                    "id": row.id,
                    "member_id": row.member_id,
                    "character_id": row.character_id,
                    "snapshot_json": copy.deepcopy(row.snapshot_json or {}),
                    "state_json": copy.deepcopy(row.state_json or {}),
                    "approval_status": row.approval_status,
                }
            )
        items = []
        for item in session.scalars(
            select(ItemInstance).where(ItemInstance.room_id == room.id)
        ).all():
            items.append(
                {
                    "id": item.id,
                    "owner_profile_id": item.owner_profile_id,
                    "owner_member_id": getattr(item, "owner_member_id", None),
                    "container": item.container,
                    "item_type": item.item_type,
                    "name": item.name,
                    "description": item.description,
                    "uses_remaining": item.uses_remaining,
                    "effects_json": copy.deepcopy(item.effects_json or []),
                    "visibility": item.visibility,
                    "node_id": item.node_id,
                    "clue_id": item.clue_id,
                    "source_type": item.source_type,
                    "source_id": item.source_id,
                    "status": item.status,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                }
            )
        return {
            "title": room.title,
            "status": room.status,
            "difficulty": room.difficulty,
            "visibility": room.visibility,
            "allow_late_join": room.allow_late_join,
            "allow_custom_character": room.allow_custom_character,
            "time_target_min": room.time_target_min,
            "started_at": room.started_at.isoformat() if room.started_at else None,
            "ended_at": room.ended_at.isoformat() if room.ended_at else None,
            "state_json": copy.deepcopy(room.state_json or {}),
            "run_sheet_json": copy.deepcopy(room.run_sheet_json or {}),
            "scene_json": copy.deepcopy((scene.scene_json if scene else {}) or {}),
            "characters": characters,
            "items": items,
        }

    def create_checkpoint(
        self, session_id: int, profile_id: int, label: str = ""
    ) -> dict[str, Any]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if room.status not in {"playing", "paused", "ended"}:
                raise GameError("ROOM_STATE_INVALID", "当前状态不能保存检查点", 409)
            snapshot = self._room_checkpoint_snapshot(session, room)
            checkpoint_id = secrets.token_hex(6)
            payload = {
                "checkpoint_id": checkpoint_id,
                "label": str(label or "").strip()[:80],
                "created_at": utcnow().isoformat(),
                "turn_count": int((room.state_json or {}).get("turn_count", 0) or 0),
                "snapshot": snapshot,
            }
            event = self.repo.append_event(
                session,
                room,
                "room.checkpoint",
                "dm",
                "dm",
                "system",
                None,
                payload,
                canon=True,
            )
            return {
                "checkpoint_id": checkpoint_id,
                "label": payload["label"],
                "seq": event.seq,
                "created_at": payload["created_at"],
                "turn_count": payload["turn_count"],
            }

    def list_checkpoints(self, session_id: int, profile_id: int) -> list[dict[str, Any]]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if self.repo.get_member_by_profile(session, room.id, profile_id) is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            events = session.scalars(
                select(Event)
                .where(Event.room_id == room.id, Event.type == "room.checkpoint")
                .order_by(Event.seq)
            ).all()
            return [
                {
                    "checkpoint_id": str((event.payload_json or {}).get("checkpoint_id") or ""),
                    "label": str((event.payload_json or {}).get("label") or ""),
                    "seq": event.seq,
                    "created_at": str((event.payload_json or {}).get("created_at") or ""),
                    "turn_count": int((event.payload_json or {}).get("turn_count") or 0),
                }
                for event in events
            ]

    def restore_checkpoint(
        self, session_id: int, profile_id: int, checkpoint_id: str
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            candidates = session.scalars(
                select(Event)
                .where(Event.room_id == room.id, Event.type == "room.checkpoint")
                .order_by(Event.seq.desc())
            ).all()
            target = next(
                (
                    item
                    for item in candidates
                    if str((item.payload_json or {}).get("checkpoint_id") or "")
                    == checkpoint_id
                ),
                None,
            )
            if target is None:
                raise GameError("CHECKPOINT_NOT_FOUND", "检查点不存在", 404)
            snapshot = (target.payload_json or {}).get("snapshot") or {}
            if not isinstance(snapshot, dict):
                raise GameError("CHECKPOINT_INVALID", "检查点数据不完整", 409)
            for field in (
                "title",
                "status",
                "difficulty",
                "visibility",
                "allow_late_join",
                "allow_custom_character",
                "time_target_min",
            ):
                if field in snapshot:
                    setattr(room, field, snapshot[field])
            from datetime import datetime
            for field in ("started_at", "ended_at"):
                raw = snapshot.get(field)
                if raw:
                    try:
                        setattr(room, field, datetime.fromisoformat(str(raw)))
                    except ValueError:
                        pass
                else:
                    setattr(room, field, None)
            self.repo.update_run_sheet(
                session,
                room,
                snapshot.get("run_sheet_json") or {},
            )
            self.repo.update_state(
                session,
                room,
                snapshot.get("state_json") or {},
            )
            room.updated_at = utcnow()
            scene = self.repo.get_scene(session, room.id)
            scene_json = copy.deepcopy(snapshot.get("scene_json") or {})
            if scene is not None and scene_json:
                self.repo.update_scene(session, scene, scene_json)
            for row in snapshot.get("characters") or []:
                if not isinstance(row, dict):
                    continue
                room_character = session.get(RoomCharacter, int(row.get("id") or 0))
                if room_character is None or room_character.room_id != room.id:
                    continue
                room_character.character_id = row.get("character_id")
                room_character.snapshot_json = copy.deepcopy(row.get("snapshot_json") or {})
                room_character.state_json = copy.deepcopy(row.get("state_json") or {})
                room_character.approval_status = str(
                    row.get("approval_status") or "approved"
                )
                session.add(room_character)
            session.execute(delete(ItemInstance).where(ItemInstance.room_id == room.id))
            from datetime import datetime as _dt
            for row in snapshot.get("items") or []:
                if not isinstance(row, dict):
                    continue
                created = row.get("created_at")
                updated = row.get("updated_at")
                item = ItemInstance(
                    id=row.get("id"),
                    room_id=room.id,
                    owner_profile_id=row.get("owner_profile_id"),
                    owner_member_id=row.get("owner_member_id"),
                    container=row.get("container") or "personal",
                    item_type=row.get("item_type") or "session_item",
                    name=row.get("name") or "",
                    description=row.get("description") or "",
                    uses_remaining=row.get("uses_remaining"),
                    effects_json=copy.deepcopy(row.get("effects_json") or []),
                    visibility=row.get("visibility") or "personal",
                    node_id=row.get("node_id"),
                    clue_id=row.get("clue_id"),
                    source_type=row.get("source_type") or "",
                    source_id=row.get("source_id") or "",
                    status=row.get("status") or "active",
                    created_at=_dt.fromisoformat(created) if created else utcnow(),
                    updated_at=_dt.fromisoformat(updated) if updated else None,
                )
                session.add(item)
            self.repo.append_event(
                session,
                room,
                "room.checkpoint.restored",
                "dm",
                "dm",
                "system",
                None,
                {
                    "checkpoint_id": checkpoint_id,
                    "from_seq": target.seq,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def list_scenes(self, session_id: int, profile_id: int) -> list[dict[str, Any]]:
        """列出当前活跃的分头场景，供玩家加入。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if self.repo.get_member_by_profile(session, room.id, profile_id) is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            state = dict(room.state_json or {})
            scenes = dict(state.get("scene_states") or {})
            scene_json = {}
            scene_row = self.repo.get_scene(session, room.id)
            if scene_row is not None:
                scene_json = scene_row.scene_json or {}
            zone_names = {
                zone.get("id"): zone.get("name", zone.get("id", ""))
                for zone in scene_json.get("zones", [])
            }
            items: list[dict[str, Any]] = []
            for scene_id, scene in scenes.items():
                if not isinstance(scene, dict):
                    continue
                participants = []
                for participant_id in scene.get("participants") or []:
                    member = self.repo.get_member_by_profile(
                        session, room.id, int(participant_id)
                    )
                    if member is None:
                        continue
                    character = self.repo.get_room_character_for_member(
                        session, room.id, member.id
                    )
                    participants.append(
                        {
                            "profile_id": int(participant_id),
                            "name": (
                                str((character.state_json or {}).get("name") or "玩家")
                                if character
                                else "玩家"
                            ),
                        }
                    )
                scene_state = scene.get("state") or {}
                node_id = str(scene_state.get("current_node_id") or "")
                node_title = ""
                for node in (room.run_sheet_json or {}).get("key_nodes", []):
                    if node.get("id") == node_id:
                        node_title = str(node.get("title") or "")
                        break
                zone_id = str(scene.get("scene_id") or "")
                items.append(
                    {
                        "scene_id": scene_id,
                        "scene_name": zone_names.get(zone_id, zone_id),
                        "node_title": node_title,
                        "participants": participants,
                        "joined": any(
                            int(item["profile_id"]) == int(profile_id)
                            for item in participants
                        ),
                    }
                )
            return items

    def join_scene(
        self, session_id: int, profile_id: int, scene_id: str
    ) -> SessionView:
        """加入一个分头场景；如已在其他场景则先归队。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            shared = dict(room.state_json or {})
            scene_row = self.repo.get_scene(session, room.id)
            character = self._member_character(session, room, member)
            _scene_id, _state, shared = self._ensure_solo_scene(
                shared,
                room,
                profile_id,
                join_scene_id=scene_id,
                scene_json=(scene_row.scene_json if scene_row else None) or {},
                participant_name=str(active_sheet(character).get("name") or "玩家"),
            )
            self.repo.update_state(session, room, shared)
            self.repo.append_event(
                session,
                room,
                "party.scene_joined",
                "table",
                "table",
                "player",
                member.id,
                {"profile_id": profile_id, "scene_id": scene_id},
            )
            return self._build_view(session, room, profile_id=profile_id)

    def rejoin_party(self, session_id: int, profile_id: int) -> SessionView:
        """结束单独行动：合并私密线索，删除并行场景，回到共享场景。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            shared = dict(room.state_json or {})
            shared = self._merge_solo_scene(shared, profile_id)
            self.repo.update_state(session, room, shared)
            self.repo.append_event(
                session,
                room,
                "party.rejoined",
                "table",
                "table",
                "player",
                member.id,
                {"profile_id": profile_id},
            )
            return self._build_view(session, room, profile_id=profile_id)

    @staticmethod
    def _secret_lines_for_room(session: Session, room_id: int) -> list[str]:
        """房间内所有角色暗线原文；只用于输出前脱敏，不进入任何 AI 上下文。"""
        secrets: list[str] = []
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        ).all()
        for row in rows:
            sheet = active_sheet(row)
            secret = str(sheet.get("secret_line") or "").strip()
            if len(secret) >= 4 and secret not in secrets:
                secrets.append(secret)
        return secrets

    @staticmethod
    def _strip_secrets(text: str, secrets: list[str]) -> str:
        cleaned = str(text or "")
        for secret in secrets:
            if secret and secret in cleaned:
                cleaned = cleaned.replace(secret, "……")
        return cleaned

    def ensure_ai_introductions(self, session_id: int) -> list[dict[str, Any]]:
        """开局 AI 自我介绍：每个角色只用公开档案独立生成，只做一次。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                return []
            state = dict(room.state_json or {})
            intro = dict(state.get("ai_intro") or {})
            if intro.get("complete") is True:
                return []
            members = [
                member
                for member in self.repo.list_members(session, room.id)
                if member.is_ai
            ]
            members.sort(key=lambda item: (item.seat_no or 0, item.id))
            profiles: list[dict[str, Any]] = []
            for member in members:
                room_character = self.repo.get_room_character_for_member(
                    session, room.id, member.id
                )
                if room_character is None:
                    continue
                sheet = active_sheet(room_character)
                profiles.append(
                    {
                        "member_id": member.id,
                        "name": str(sheet.get("name") or "AI 同伴"),
                        "profile": AIPlayerService.public_character_profile(sheet),
                    }
                )
            if not profiles:
                return []
            last_narrative = session.scalar(
                select(Event)
                .where(
                    Event.room_id == room.id,
                    Event.type == "narrative.completed",
                )
                .order_by(Event.seq.desc())
                .limit(1)
            )
            narrative_seq = int(last_narrative.seq) if last_narrative else 0
            ordered_ids = AIDirectorAgent.plan_intro(profiles)
            profile_by_id = {int(item["member_id"]): item for item in profiles}
            pending = [
                profile_by_id[member_id]
                for member_id in ordered_ids
                if str(member_id) not in dict(intro.get("done") or {})
            ]
            if not pending:
                intro["narrative_seq"] = intro.get("narrative_seq") or narrative_seq
                intro["done"] = dict(intro.get("done") or {})
                intro["complete"] = True
                state["ai_intro"] = intro
                self.repo.update_state(session, room, state)
                return []
            room_title = room.title
            premise = str((room.run_sheet_json or {}).get("premise") or "")
            secret_lines = self._secret_lines_for_room(session, room.id)

        def _intro_for(item: dict[str, Any]) -> tuple[dict[str, Any], str]:
            text = AIPlayerService().introduce(
                room_title=room_title,
                premise=premise,
                profile=item["profile"],
            )
            text = " ".join(str(text or "").split()).strip()
            text = self._strip_secrets(text, secret_lines)[:160]
            return item, text

        if len(pending) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(pending))) as pool:
                results = list(pool.map(_intro_for, pending))
        else:
            results = [_intro_for(pending[0])]

        created: list[dict[str, Any]] = []
        with db_session() as session:
            room = self._require_room(session, session_id)
            state = dict(room.state_json or {})
            intro = dict(state.get("ai_intro") or {})
            intro["narrative_seq"] = intro.get("narrative_seq") or narrative_seq
            done = dict(intro.get("done") or {})
            for item, text in results:
                member_id = int(item["member_id"])
                key = str(member_id)
                if key in done or not text:
                    continue
                event = self.repo.append_event(
                    session,
                    room,
                    "room.chat",
                    "table",
                    "table",
                    "ai",
                    member_id,
                    {
                        "text": text,
                        "author_name": item["name"],
                        "ai": True,
                        "member_id": member_id,
                        "phase": "intro",
                        "narrative_seq": int(intro.get("narrative_seq") or 0),
                    },
                )
                done[key] = int(event.seq)
                created.append(
                    {
                        "member_id": member_id,
                        "name": item["name"],
                        "text": text,
                        "event_seq": int(event.seq),
                    }
                )
            intro["done"] = done
            intro["complete"] = all(str(member_id) in done for member_id in ordered_ids)
            state["ai_intro"] = intro
            self.repo.update_state(session, room, state)
        return created

    def discussion_chat(
        self, session_id: int, profile_id: int, text: str
    ) -> SessionView:
        """讨论区对全体发言：由调度 Agent 选择相关的 AI 角色 Agent 回应。"""
        content = str(text or "").strip()
        if not content:
            raise GameError("EMPTY_CHAT", "消息不能为空", 422)
        self.ensure_ai_introductions(session_id)
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            profile = self.repo.get_profile(session, profile_id)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": content,
                    "author_name": profile.display_name if profile else "玩家",
                    "addressed_to": "all",
                },
            )
            if room.status != "playing":
                return self._build_view(session, room, profile_id=profile_id)
            ai_members = [
                item
                for item in self.repo.list_members(session, room.id)
                if item.is_ai
            ]
            if not ai_members:
                return self._build_view(session, room, profile_id=profile_id)
            state = dict(room.state_json or {})
            run_sheet = room.run_sheet_json or {}
            node = next(
                (
                    item
                    for item in run_sheet.get("key_nodes", [])
                    if item.get("id") == state.get("current_node_id")
                ),
                None,
            )
            messages = self.repo.list_messages(
                session, room.id, include_chat=True
            )
            recent_narration = [
                item.text for item in messages if item.kind == "narration"
            ][-3:]
            recent_chat = [
                item.text for item in messages if item.kind == "chat"
            ][-8:]
            if recent_chat and recent_chat[-1] == content:
                prior_chat = recent_chat[:-1]
            else:
                prior_chat = recent_chat
            party = AIPlayerService._speaker_party(session, room.id, ai_members)
            characters: dict[int, dict[str, Any]] = {}
            for ai_member in ai_members:
                room_character = self.repo.get_room_character_for_member(
                    session, room.id, ai_member.id
                )
                if room_character is not None:
                    characters[ai_member.id] = active_sheet(room_character)
            room_title = room.title
            premise = str(run_sheet.get("premise") or "")
            secret_lines = self._secret_lines_for_room(session, room.id)

        plan = AIDirectorAgent().choose_speakers(
            stage="discussion",
            room_title=room_title,
            premise=premise,
            narrative="\n".join(recent_narration),
            discussion=prior_chat,
            party=party,
            player_message=content,
            limit=max(1, int(settings.ai_discussion_max_speakers)),
        )
        replies: list[tuple[int, str, str]] = []
        for member_id in plan.get("speaker_ids") or []:
            character = characters.get(int(member_id))
            if character is None:
                continue
            reply = self.ai_players.reply_to_player(
                room_title=room_title,
                premise=premise,
                node=node,
                character=character,
                recent_narration=recent_narration[-2:],
                recent_chat=recent_chat[-6:],
                message=content,
            )
            reply = self._strip_secrets(reply, secret_lines)
            reply = " ".join(str(reply or "").split()).strip()[:160]
            if reply:
                replies.append(
                    (int(member_id), str(character.get("name") or "AI 同伴"), reply)
                )
        with db_session() as session:
            room = self._require_room(session, session_id)
            for member_id, name, reply in replies:
                self.repo.append_event(
                    session,
                    room,
                    "room.chat",
                    "table",
                    "table",
                    "ai",
                    member_id,
                    {
                        "text": reply,
                        "author_name": name,
                        "ai": True,
                        "member_id": member_id,
                        "phase": "discussion",
                    },
                )
            return self._build_view(session, room, profile_id=profile_id)

    def ai_chat(
        self, session_id: int, profile_id: int, member_id: int, text: str
    ) -> SessionView:
        """人类玩家在讨论区与指定 AI 同伴对话；AI 只回应，不执行行动。"""
        content = str(text or "").strip()
        if not content:
            raise GameError("EMPTY_CHAT", "消息不能为空", 422)
        self.ensure_ai_introductions(session_id)
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            target = session.get(RoomMember, int(member_id))
            if target is None or target.room_id != room.id or not target.is_ai:
                raise GameError("AI_MEMBER_NOT_FOUND", "找不到该 AI 同伴", 404)
            profile = self.repo.get_profile(session, profile_id)
            target_character = active_sheet(
                self._member_character(session, room, target)
            )
            run_sheet = room.run_sheet_json or {}
            state = dict(room.state_json or {})
            node = next(
                (
                    item
                    for item in run_sheet.get("key_nodes", [])
                    if item.get("id") == state.get("current_node_id")
                ),
                None,
            )
            public_messages = self.repo.list_messages(
                session, room.id, include_chat=True
            )
            recent_narration = [
                item.text for item in public_messages if item.kind == "narration"
            ][-3:]
            recent_chat = [
                item.text for item in public_messages if item.kind == "chat"
            ][-8:]
            room_title = room.title
            premise = str(run_sheet.get("premise") or "")
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": content,
                    "author_name": profile.display_name if profile else "玩家",
                    "target_member_id": target.id,
                },
            )
        reply = self.ai_players.reply_to_player(
            room_title=room_title,
            premise=premise,
            node=node,
            character=target_character,
            recent_narration=recent_narration,
            recent_chat=recent_chat,
            message=content,
        )
        with db_session() as session:
            secret_lines = self._secret_lines_for_room(session, room_id=session_id)
        reply = self._strip_secrets(reply, secret_lines)
        with db_session() as session:
            room = self._require_room(session, session_id)
            target_row = session.get(RoomMember, target.id)
            if target_row is not None and room.status in {"lobby", "playing"}:
                self.repo.append_event(
                    session,
                    room,
                    "room.chat",
                    "table",
                    "table",
                    "ai",
                    target.id,
                    {
                        "text": reply,
                        "author_name": str(target_character.get("name") or "AI 同伴"),
                        "ai": True,
                    },
                )
            return self._build_view(session, room, profile_id=profile_id)

    def room_chat(self, session_id: int, profile_id: int, text: str) -> SessionView:
        text = text.strip()
        if not text:
            raise GameError("EMPTY_CHAT", "消息不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            profile = self.repo.get_profile(session, profile_id)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": text,
                    "author_name": profile.display_name if profile else "玩家",
                    "ooc": True,
                },
            )
            return self._build_view(session, room, profile_id=profile_id)

    def kp_ooc_chat(
        self, session_id: int, profile_id: int, text: str
    ) -> SessionView:
        """AI KP 只读桌聊：只对话、只读公开快照、不提供工具、不改变状态。

        对话写入 room.chat 公开频道，所有玩家可见；人类 KP 房间不可用。
        """
        content = str(text or "").strip()
        if not content:
            raise GameError("EMPTY_CHAT", "消息不能为空", 422)
        started_perf = time.perf_counter()
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.dm_mode:
                raise GameError(
                    "KP_OOC_DISABLED",
                    "人类主持房间请直接与主持人交流，KP(AI) 桌聊仅用于 AI 主持房间",
                    409,
                )
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if room.status not in {"lobby", "playing", "paused"}:
                raise GameError(
                    "ROOM_NOT_PLAYING",
                    f"房间当前状态为 {room.status}，不能使用 KP(AI) 桌聊",
                    409,
                )
            prep_phase = room.status == "lobby"
            profile = self.repo.get_profile(session, profile_id)
            snapshot = build_public_snapshot(session, self.repo, room)
            history = public_chat_history(
                session,
                self.repo,
                room,
                limit=int(settings.kp_ooc_history_limit or 8),
            )
            master_label = master_label_for_ruleset(room.ruleset_id)
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": content,
                    "author_name": profile.display_name if profile else "玩家",
                    "ooc": True,
                    "target": "kp",
                    **({"phase": "prep_chat"} if prep_phase else {}),
                },
            )
            room_id = room.id
            secret_lines = self._secret_lines_for_room(session, room_id=room_id)
            gm_truth = str(
                ((room.run_sheet_json or {}).get("gm_truth") or "")
            ).strip()
        context = build_kp_ooc_context(
            snapshot,
            history=history,
            question=content,
            master_label=master_label,
        )
        reply = ""
        source = ""
        llm_error = ""
        usage: dict[str, Any] = {}
        use_llm = bool(
            settings.kp_ooc_llm_enabled
            and settings.llm_provider != "mock"
            and self.llm is not None
        )
        if use_llm:
            try:
                result = self.llm.respond(context)
                advice = str(result.narration or "").strip()
                meta = result.meta if isinstance(result.meta, dict) else {}
                if (
                    advice
                    and not meta.get("fallback")
                    and advice not in {"……", "…"}
                ):
                    reply = advice
                    source = "llm_kp_ooc"
                    usage = dict(result.usage or {})
                else:
                    llm_error = str(
                        meta.get("error_kind") or "empty_response"
                    )[:200]
            except Exception as exc:  # noqa: BLE001 - 显式降级
                llm_error = str(exc)[:300]
        if not reply:
            if use_llm:
                reply = (
                    "（KP 同步模型暂不可用，以下为公开进度摘要）\n"
                    + public_progress_summary(snapshot)
                )
                source = "kp_ooc_fallback"
            else:
                reply = public_progress_summary(snapshot)
                source = "kp_ooc_deterministic"
        forbidden_terms = [gm_truth] if len(gm_truth) >= 4 else []
        sanitized = sanitize_public_kp_reply(
            reply,
            secrets=secret_lines,
            forbidden_terms=forbidden_terms,
        )
        reply = str(sanitized["reply"] or "")
        guard_issues = list(sanitized.get("guard_issues") or [])
        guarded = bool(sanitized.get("guarded"))
        if guarded:
            source = "kp_ooc_guarded"
        latency_ms = round((time.perf_counter() - started_perf) * 1000, 1)
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or 0) or (
            prompt_tokens + completion_tokens
        )
        with db_session() as session:
            room = self._require_room(session, session_id)
            ai_name = f"{master_label_for_ruleset(room.ruleset_id)}（AI）"
            payload: dict[str, Any] = {
                "text": reply,
                "author_name": ai_name,
                "ooc": True,
                "target": "kp",
                "from": "ai_kp",
                "ai": True,
                "source": source,
                "state_unchanged": True,
                "snapshot_hash": snapshot.get("snapshot_hash", ""),
                "guarded": guarded,
                "guard_issues": guard_issues,
                "latency_ms": latency_ms,
                **({"phase": "prep_chat"} if room.status == "lobby" else {}),
            }
            if llm_error:
                payload["llm_error"] = llm_error
            if usage:
                payload["usage"] = usage
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "ai",
                None,
                payload,
            )
            self.analytics.record_interaction(
                session,
                room,
                profile_id=profile_id,
                input_type="kp_ooc",
                node_id=str((room.state_json or {}).get("current_node_id") or ""),
                response_ms=latency_ms,
                fallback=source != "llm_kp_ooc",
                llm_calls=1 if source == "llm_kp_ooc" else 0,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                source_id=str(snapshot.get("snapshot_hash") or ""),
            )
            return self._build_view(session, room, profile_id=profile_id)

    def decide_member_character(
        self,
        session_id: int,
        host_profile_id: int,
        member_id: int,
        approve: bool,
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, host_profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id or member.role == "gm":
                raise GameError("MEMBER_NOT_FOUND", "玩家不存在", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_CHARACTER_MISSING", "玩家还没有角色卡", 409)
            room_character.approval_status = "approved" if approve else "rejected"
            if member.is_ai:
                # 人类 KP 模式下，AI 玩家必须先通过角色审批才能准备；
                # 批准后自动进入已准备状态，退回则保持未准备。
                member.ready = bool(approve)
            self.repo.append_event(
                session,
                room,
                "character.approved" if approve else "character.rejected",
                "table",
                "table",
                "system",
                None,
                {"member_id": member.id, "approval": room_character.approval_status},
            )
            return self._build_view(session, room, profile_id=host_profile_id)

    def get_member_character(
        self, session_id: int, host_profile_id: int, member_id: int
    ) -> dict:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, host_profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id:
                raise GameError("MEMBER_NOT_FOUND", "玩家不存在", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_CHARACTER_MISSING", "玩家还没有角色卡", 409)
            sheet = copy.deepcopy(
                room_character.state_json or room_character.snapshot_json or {}
            )
            mode = str(room_character.story_injection or "story_agent")
            # 人类 KP 模式下，所有玩家（含 AI 玩家与其他人类扮演角色）的
            # 完整角色卡都应对 KP 可见，供其审批与主持时查阅。
            return {
                "member_id": member.id,
                "approval_status": room_character.approval_status,
                "story_injection": mode,
                "character_hidden": False,
                "sheet": sheet,
            }

    def gm_assist(self, session_id: int, profile_id: int, messages: list[dict]) -> dict:
        """真人 KP 的 AI 辅助：真实模型顾问 + 确定性规则摘要兜底。

        - 真实模型可用时为 KP 生成可执行建议；mock 测试环境保留确定性摘要；
        - LLM 失败/空返回时显式标注规则摘要降级并记录错误，不伪装成模型建议；
        - 事件落 dm 频道，只给 KP 看，沿用 assist_seq 采纳率与 KP 反馈归因。
        """
        started_perf = time.perf_counter()
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            state = dict(room.state_json or {})
            run_sheet = room.run_sheet_json or {}
            ruleset, _pack = self._resolve_room_ruleset(session, room)
            current_id = state.get("current_node_id")
            node = next(
                (
                    item
                    for item in run_sheet.get("key_nodes", [])
                    if item.get("id") == current_id
                ),
                None,
            )
            remaining = [
                item.get("title", item.get("id"))
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") not in set(state.get("resolved_nodes") or [])
                and not is_recovery_node(item)
            ]
            remaining_nodes = [
                {
                    "title": str(item.get("title") or item.get("id") or ""),
                    "guidance": str(
                        ((item.get("guidance") or {}).get("story")
                         if isinstance(item.get("guidance"), dict)
                         else "")
                        or ""
                    )[:200],
                }
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") not in set(state.get("resolved_nodes") or [])
                and not is_recovery_node(item)
            ][:8]
            discovered_clues = [
                {
                    "text": str(clue.get("text") or "")[:300],
                    "source_note": str(clue.get("source_note") or "")[:200],
                }
                for clue in run_sheet.get("clues", [])
                if clue.get("id") in set(state.get("clues") or [])
            ]
            basis_lines = [
                f"当前节点：{(node or {}).get('title', '未知')}",
                "后续可能节点：" + " → ".join(str(item) for item in remaining),
                "已发现线索："
                + "、".join(
                    clue.get("text", "")
                    for clue in run_sheet.get("clues", [])
                    if clue.get("id") in set(state.get("clues") or [])
                ),
            ]
            user_messages = [
                str(message.get("content") or "").strip()
                for message in messages
                if message.get("role") == "user"
                and str(message.get("content") or "").strip()
            ]
            history_limit = max(1, int(settings.gm_assist_history_limit or 12))
            history = [
                {
                    "role": "assistant"
                    if str(message.get("role") or "") == "assistant"
                    else "user",
                    "content": str(message.get("content") or "").strip()[:1200],
                }
                for message in messages[-history_limit:]
                if str(message.get("content") or "").strip()
            ]
            secret_threads = session.scalars(
                select(SecretThread).where(SecretThread.room_id == room.id)
            ).all()
            secret_thread_rows = [
                {
                    "reason": str(thread.reason or ""),
                    "status": str(thread.status or ""),
                    "default_choice": str(thread.default_choice or ""),
                    "secret_line": str(thread.secret_line or "")[:400],
                }
                for thread in secret_threads
            ]
            if secret_thread_rows:
                basis_lines.append(
                    "暗线线程："
                    + "；".join(
                        f"{item['reason']}（{item['status']}，默认 {item['default_choice']}）"
                        f"｜暗线：{item['secret_line']}"
                        for item in secret_thread_rows
                    )
                )
            # 仅提交给人类 KP 的角色，其背景与暗线在本面板显示。
            kp_notes: list[str] = []
            for member in self.repo.list_members(session, room.id):
                if member.role == "gm":
                    continue
                room_character = self.repo.get_room_character_for_member(
                    session, room.id, member.id
                )
                if room_character is None:
                    continue
                if str(room_character.story_injection or "") != "kp":
                    continue
                sheet = active_sheet(room_character)
                background = sheet.get("background")
                if isinstance(background, dict):
                    background_text = str(
                        background.get("personal_description")
                        or background.get("ideology")
                        or ""
                    )
                else:
                    background_text = str(background or sheet.get("story") or "")
                secret_line = str(sheet.get("secret_line") or "").strip()
                if background_text or secret_line:
                    kp_notes.append(
                        f"{sheet.get('name') or '角色'}："
                        f"背景={background_text[:200] or '无'}；"
                        f"暗线={secret_line[:200] or '无'}"
                    )
            if kp_notes:
                basis_lines.append("已提交给 KP 的角色资料：" + "；".join(kp_notes))
            if user_messages:
                basis_lines.append(f"你问：{user_messages[-1]}")
            basis_lines.append("我可以继续帮你梳理节点、NPC 动机和暗线。")
            basis = "\n".join(line for line in basis_lines if line.strip())
            recent_messages = self.repo.list_messages(
                session, room.id, include_chat=False
            )[-6:]
            recent_narrative = [
                str(message.text or "")[:400]
                for message in recent_messages
                if str(message.kind or "") == "narration"
            ][-2:]
            npc_rows = [
                {
                    "name": str(npc.get("name") or ""),
                    "role": str(npc.get("role") or ""),
                    "goal": str(npc.get("goal") or "")[:200],
                    "attitude": str(npc.get("attitude") or "")[:160],
                    "secret": str(npc.get("secret") or "")[:240],
                }
                for npc in run_sheet.get("npcs", [])
                if isinstance(npc, dict)
            ][:6]
            current_guidance = (
                node.get("guidance") if node and isinstance(node.get("guidance"), dict) else {}
            )
            current_card = (
                node.get("scene_card")
                if node and isinstance(node.get("scene_card"), dict)
                else {}
            )
            assist_context = {
                "phase": "gm_assist",
                "mode": "gm_assist",
                "ruleset": {
                    "id": ruleset.descriptor.id,
                    "system_prompt": ruleset.prompt_fragment(
                        module=None, scene=run_sheet.get("scene"), state=state
                    ),
                },
                "room": {
                    "title": room.title,
                    "dm_mode": bool(room.dm_mode),
                    "ruleset_id": room.ruleset_id,
                },
                "world": {
                    "premise": str(run_sheet.get("premise") or ""),
                    "current_node": {
                        "title": str((node or {}).get("title") or ""),
                        "guidance": {
                            key: str(value or "")[:400]
                            for key, value in current_guidance.items()
                        },
                        "scene_goal": str(current_card.get("scene_goal") or "")[:300],
                        "conflict": str(current_card.get("conflict") or "")[:300],
                        "beats_done": int(
                            (state.get("node_beats") or {}).get(str(current_id), 0) or 0
                        ),
                        "beats_required": int((node or {}).get("beats_required") or 1),
                    },
                    "remaining_nodes": remaining_nodes,
                    "discovered_clues": discovered_clues,
                    "npcs": npc_rows,
                    "recent_narrative": recent_narrative,
                    "case_facts": run_sheet.get("case_facts") or {},
                    "gm_truth": str(run_sheet.get("gm_truth") or "")[:2000],
                },
                "state": {
                    "clock_min": int(state.get("clock_min", 0) or 0),
                    "flags": list(state.get("flags") or [])[:30],
                    "ending_id": state.get("ending_id"),
                },
                "gm_assist": {
                    "basis": basis,
                    "question": user_messages[-1] if user_messages else "",
                    "history": history,
                    "secret_threads": secret_thread_rows,
                    "kp_notes": kp_notes,
                },
            }
        use_llm = bool(settings.gm_assist_llm_enabled) and (
            settings.llm_provider != "mock"
        )
        reply = ""
        source = "story_assist"
        llm_error = ""
        llm_usage: dict[str, Any] = {}
        if use_llm:
            result, error = self._safe_respond(assist_context, "")
            advice = str(result.narration or "").strip()
            meta = result.meta if isinstance(result.meta, dict) else {}
            if (
                not error
                and advice
                and not meta.get("fallback")
                and advice not in {"……", "…"}
            ):
                reply = advice
                source = "llm_kp_assist"
                llm_usage = dict(result.usage or {})
            else:
                llm_error = str(error or "empty_response")[:200]
        if not reply:
            reply = basis
            if use_llm:
                reply = "（AI 辅助模型暂不可用，以下为规则摘要）\n" + basis
                source = "story_assist_fallback"
        with db_session() as session:
            room = self._require_room(session, session_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            payload: dict[str, Any] = {"reply": reply, "from": source}
            if llm_error:
                payload["llm_error"] = llm_error
            if llm_usage:
                payload["usage"] = llm_usage
            assist_event = self.repo.append_event(
                session,
                room,
                "gm.assist",
                "dm",
                "dm",
                "ai",
                None,
                payload,
            )
            # GM 提问内容不落埋点，只记录“用了几次辅助”。
            self.analytics.record_interaction(
                session,
                room,
                profile_id=profile_id,
                input_type="gm_assist",
                node_id=str((room.state_json or {}).get("current_node_id") or ""),
                response_ms=(time.perf_counter() - started_perf) * 1000,
                narration_seq=assist_event.seq,
            )
            # 前端把 event_seq 与这条建议绑定，发送到桌上时回传，用于统计采纳率。
            return {
                "reply": reply,
                "event_seq": assist_event.seq,
                "source": source,
            }

    def gm_assist_send(
        self,
        session_id: int,
        profile_id: int,
        text: str,
        assist_seq: int | None = None,
    ) -> SessionView:
        text = text.strip()
        if not text:
            raise GameError("EMPTY_CHAT", "消息不能为空", 422)
        started_perf = time.perf_counter()
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if not room.dm_mode:
                raise GameError("NOT_GM_ROOM", f"这个房间不是主 {master_label_for_ruleset(room.ruleset_id)} 模式", 409)
            profile = self.repo.get_profile(session, profile_id)
            self.repo.append_event(
                session,
                room,
                "narrative.completed",
                "table",
                "table",
                "human",
                None,
                {
                    "text": text,
                    "author_name": profile.display_name if profile else master_label_for_ruleset(room.ruleset_id),
                    "assist_seq": assist_seq,
                },
            )
            # GM 旁白正文不重复写入埋点；它已经在公开事件里。
            self.analytics.record_interaction(
                session,
                room,
                profile_id=profile_id,
                input_type="gm_narration",
                node_id=str((room.state_json or {}).get("current_node_id") or ""),
                response_ms=(time.perf_counter() - started_perf) * 1000,
                assist_seq=assist_seq,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def _trace_tool_call(
        self,
        session: Session,
        room: Room,
        tool: str,
        args: dict[str, Any],
        result: dict[str, Any],
        *,
        phase: str,
        turn_id: str = "",
    ) -> None:
        """Agent 调试追踪：工具调用只进 DM 频道，不影响玩家可见事件。"""
        self.repo.append_event(
            session,
            room,
            "agent.tool_call",
            "dm",
            "dm",
            "system",
            None,
            {
                "phase": phase,
                "tool": tool,
                "args": args,
                "ok": bool(result.get("ok")),
                "error": result.get("error"),
                "code": result.get("code"),
                "policy": result.get("policy"),
                "idempotent_replay": bool(result.get("idempotent_replay")),
                "result": result.get("result"),
                "turn_id": turn_id,
            },
            canon=False,
        )

    def get_agent_trace(
        self,
        session_id: int,
        profile_id: int,
        *,
        ruleset_mode: str | None = None,
        event_type: str | None = None,
        turn_id: str | None = None,
        include_interactions: bool = True,
    ) -> list[dict]:
        """房主/调试者查看 Agent 工具调用、交互埋点与降级记录。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            actual_mode = agent_config_for_room(room).mode
            if ruleset_mode and ruleset_mode != actual_mode:
                # 房间只属于一个游戏；请求别的模式说明调试目标不匹配。
                return []
            return self.repo.list_agent_trace(
                session,
                room.id,
                ruleset_mode=ruleset_mode or actual_mode,
                ruleset_ids=(ruleset_modes().get(ruleset_mode or actual_mode, [])),
                event_type=event_type,
                turn_id=turn_id,
                include_interactions=include_interactions,
            )

    def get_a2a_metrics(self, session_id: int, profile_id: int) -> dict:
        """房主/调试者查看 A2A 只读指标；不改变任何状态。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            events = [
                event
                for event in self.repo.list_events(session, room.id)
                if str(event.get("type") or "").startswith("a2a.")
            ]
            return A2AMetricsService().summarize(events)

    def list_items(
        self, session_id: int, profile_id: int, *, all_players: bool = False
    ) -> list[dict[str, Any]]:
        """玩家视角背包；房主可用 all_players 查看全队。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            state = dict(room.state_json or {})
            if all_players:
                self._require_host(room, profile_id)
                items = self.repo.list_items(
                    session,
                    room.id,
                    profile_id=None,
                    include_public=False,
                )
                names: dict[int, str] = {}
                member_names: dict[int, str] = {}
                for room_member in self.repo.list_members(session, room.id):
                    if room_member.profile_id is not None:
                        profile = self.repo.get_profile(
                            session, room_member.profile_id
                        )
                        names[room_member.profile_id] = (
                            profile.display_name if profile else ""
                        )
                    if room_member.is_ai:
                        room_character = self.repo.get_room_character_for_member(
                            session, room.id, room_member.id
                        )
                        sheet = active_sheet(room_character) if room_character else {}
                        member_names[room_member.id] = str(
                            sheet.get("name") or "AI 同伴"
                        )
                result: list[dict[str, Any]] = []
                for item in items:
                    data = self.repo.item_to_dict(item)
                    if item.owner_profile_id:
                        data["owner_name"] = names.get(item.owner_profile_id, "")
                    elif getattr(item, "owner_member_id", None):
                        data["owner_name"] = member_names.get(
                            item.owner_member_id, ""
                        )
                    else:
                        data["owner_name"] = ""
                    result.append(data)
                return result
            items = self.repo.list_items(
                session,
                room.id,
                profile_id=profile_id,
                include_public=True,
            )
            return [
                self.repo.item_to_dict(item)
                for item in items
                if item.container != "public"
                or public_item_visible(state, item.node_id, profile_id, item.clue_id)
            ]

    def items_payload(
        self,
        session_id: int,
        profile_id: int,
        *,
        all_players: bool = False,
    ) -> dict[str, Any]:
        """背包列表 + 容量；个人有上限，公共无上限。"""
        items = self.list_items(session_id, profile_id, all_players=all_players)
        with db_session() as session:
            room = self._require_room(session, session_id)
            used = len(
                self.repo.list_items(
                    session,
                    room.id,
                    profile_id=profile_id,
                    include_public=False,
                    container="personal",
                    status="active",
                )
            )
        return {
            "items": items,
            "capacity": {
                "personal_limit": settings.item_personal_capacity,
                "personal_used": used,
                "public_limit": None,
            },
        }

    def use_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """玩家使用道具：校验归属/次数，应用效果并扣次数。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if member.role == "gm":
                raise GameError("GM_CANNOT_ACT", f"{master_label_for_ruleset(room.ruleset_id)}不能使用玩家道具", 403)
            room_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            ctx = self._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                room_character=room_character,
            )
            result = self.tools.execute(ctx, "use_item", {"item_id": item_id})
            if not result.get("ok"):
                raise GameError(
                    "ITEM_USE_FAILED",
                    str(result.get("error") or "道具使用失败"),
                    422,
                )
            return result["result"]

    def share_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """玩家公开个人道具：同一件道具从个人标签改为公共标签。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if member.role == "gm":
                raise GameError("GM_CANNOT_ACT", f"{master_label_for_ruleset(room.ruleset_id)}不能公开玩家道具", 403)
            room_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            ctx = self._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                room_character=room_character,
            )
            result = self.tools.execute(ctx, "share_item", {"item_id": item_id})
            if not result.get("ok"):
                raise GameError(
                    "ITEM_SHARE_FAILED",
                    str(result.get("error") or "道具公开失败"),
                    422,
                )
            return result["result"]

    def discard_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """丢弃个人道具；不可撤销，只允许本人操作。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            item = self.repo.get_item(session, room.id, item_id)
            if item is None or item.status != "active":
                raise GameError("ITEM_NOT_FOUND", "道具不存在或已失效", 404)
            if item.container != "personal":
                raise GameError(
                    "ITEM_NOT_DISCARDABLE", "公共背包道具不能由玩家丢弃", 403
                )
            if item.owner_profile_id != profile_id:
                raise GameError("ITEM_NOT_OWNED", "这不是你的道具", 403)
            item = self.repo.update_item(session, item, status="discarded")
            item_dict = self.repo.item_to_dict(item)
            self.repo.append_event(
                session,
                room,
                "item.discarded",
                "table",
                f"player:{profile_id}",
                "player",
                None,
                {"item": item_dict},
                canon=True,
            )
            return item_dict

    def record_a2a_feedback(
        self, session_id: int, profile_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """记录 A2A 反馈；只写事件，不直接改游戏状态。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            return A2AFeedbackService(self.repo).record(session, room, payload)

    def send_gm_message(
        self,
        session_id: int,
        sender_profile_id: int,
        target_profile_id: int,
        text: str,
    ) -> SessionView:
        """真人 GM 向指定玩家的 GM 密语频道发送消息。"""
        text = text.strip()
        if not text:
            raise GameError("EMPTY_GM_MESSAGE", "密语不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if not room.dm_mode:
                raise GameError(
                    "GM_CHANNEL_DISABLED",
                    f"这个房间由 AI {master_label_for_ruleset(room.ruleset_id)} 主持，真人 {master_label_for_ruleset(room.ruleset_id)} 频道未启用",
                    403,
                )
            self._require_host(room, sender_profile_id)
            target = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == target_profile_id,
                )
            )
            if target is None or target.profile_id is None:
                raise GameError("MEMBER_NOT_FOUND", "目标玩家不在房间", 404)
            self.repo.append_event(
                session,
                room,
                "gm.message",
                f"gm:{target.profile_id}",
                f"player:{target.profile_id}",
                "human",
                None,
                {
                    "text": text,
                    "from": "human_gm",
                    "target_profile_id": target.profile_id,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=sender_profile_id)

    def list_gm_channels(self, session_id: int, profile_id: int) -> list[dict]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if not room.dm_mode:
                raise GameError("GM_CHANNEL_DISABLED", f"真人 {master_label_for_ruleset(room.ruleset_id)} 频道未启用", 403)
            self._require_host(room, profile_id)
            return self.repo.list_gm_events(session, room.id)

    def share_secret(self, session_id: int, profile_id: int) -> SessionView:
        """玩家主动同意把暗线公开到全桌；AI 不能代替玩家做这个决定。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_member(session, room, profile_id)
            room_character = self._member_character(session, room, member)
            if room_character is None:
                raise GameError("ROOM_CHARACTER_MISSING", "没有角色卡", 409)
            sheet = active_sheet(room_character)
            secret = str(sheet.get("secret_line") or "").strip()
            if not secret:
                raise GameError("SECRET_LINE_EMPTY", "当前角色没有暗线", 409)
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            self.repo.append_event(
                session,
                room,
                "secret.shared",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": f"（公开暗线）{secret}",
                    "author_name": profile.display_name if profile else "玩家",
                    "profile_id": member.profile_id,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=profile_id)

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

    @staticmethod
    def _llm_error_kind(error: str) -> str:
        """把上游错误归纳成可展示的类别，不把 API 细节直接给玩家。"""
        return TurnSettlementService.llm_error_kind(error)
    @staticmethod
    def _llm_error_text(kind: str, *, used_preset: bool = False) -> str:
        return TurnSettlementService.llm_error_text(kind, used_preset=used_preset)
    _RETRYABLE_TOOL_ERROR_MARKERS = HostPlanService.RETRYABLE_TOOL_ERROR_MARKERS

    @staticmethod
    def _text_similarity(left: str, right: str) -> float:
        return TurnOrchestrator.text_similarity(left, right)

    def _cached_plan_intent(
        self, room_id: int, rule_intent: IntentResult, text: str = ""
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        return self.turn_orchestrator.cached_plan_intent(room_id, rule_intent, text)

    def _remember_intent(
        self, room_id: int, intent: IntentResult, source: str, text: str = ""
    ) -> None:
        return self.turn_orchestrator.remember_intent(room_id, intent, source, text)

    def _preclassify_intent(
        self, text: str, rule_intent: IntentResult
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        return self.turn_orchestrator.preclassify_intent(text, rule_intent)

    @staticmethod
    def _resolve_intent_hint(
        rule_intent: IntentResult, plan: LLMResult | None
    ) -> tuple[IntentResult, str]:
        return TurnOrchestrator.resolve_intent_hint(rule_intent, plan)

    def _should_retry_plan(self, tool_results: list[dict[str, Any]]) -> bool:
        return self.host_plan.should_retry_plan(tool_results)

    @staticmethod
    def _plan_retry_hint(tool_results: list[dict[str, Any]]) -> str:
        return HostPlanService.plan_retry_hint(tool_results)

    def _check_sheet_for_actor(self, ctx: GameContext, actor: Any) -> dict[str, Any]:
        return self.host_plan.check_sheet_for_actor(ctx, actor)

    def _dedupe_check_calls(
        self, calls: list[dict[str, Any]], ctx: GameContext
    ) -> list[dict[str, Any]]:
        return self.host_plan.dedupe_check_calls(calls, ctx)

    def _execute_planned_tools(
        self,
        session_id: int,
        profile_id: int | None,
        plan: LLMResult,
        text: str,
        turn_id: str,
        *,
        visibility: str = "table",
        member_id: int | None = None,
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        rollback_on_all_failed: bool = False,
        choice: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        return self.action_turn.execute_planned_tools(
            session_id,
            profile_id,
            plan,
            text,
            turn_id,
            visibility=visibility,
            member_id=member_id,
            state_override=state_override,
            scene_id=scene_id,
            rollback_on_all_failed=rollback_on_all_failed,
            choice=choice,
        )

    @staticmethod
    def _withheld_reveal_terms(
        run_sheet: dict,
        state: dict,
        check_state: str | None,
        actor_sheet: dict | None = None,
    ) -> list[str]:
        return NarrationService.withheld_reveal_terms(
            run_sheet, state, check_state, actor_sheet
        )

    @classmethod
    def _blocked_term_replacements(
        cls,
        run_sheet: dict,
        state: dict,
        check_state: str | None,
        actor_sheet: dict | None = None,
    ) -> dict[str, str]:
        return NarrationService.blocked_term_replacements(
            run_sheet, state, check_state, actor_sheet
        )

    @staticmethod
    def _known_clue_denial_issue(
        text: str,
        run_sheet: dict,
        state: dict,
    ) -> dict[str, Any] | None:
        return NarrationService.known_clue_denial_issue(text, run_sheet, state)

    @staticmethod
    def _bigram_set(text: str) -> set[str]:
        return NarrationService.bigram_set(text)

    @classmethod
    def _undiscovered_clue_leak_terms(
        cls, text: str, run_sheet: dict, state: dict
    ) -> tuple[list[str], list[str]]:
        return NarrationService.undiscovered_clue_leak_terms(
            text, run_sheet, state
        )

    @staticmethod
    def _clue_leak_issue(clue_ids: list[str]) -> dict[str, Any]:
        return NarrationService.clue_leak_issue(clue_ids)

    @staticmethod
    def _redact_undiscovered_clue_terms(
        text: str,
        terms: list[str],
        run_sheet: dict,
        actor_sheet: dict | None = None,
    ) -> str:
        return NarrationService.redact_undiscovered_clue_terms(
            text, terms, run_sheet, actor_sheet
        )

    @staticmethod
    def _normalize_known_phrases(text: str, run_sheet: dict) -> str:
        return NarrationService.normalize_known_phrases(text, run_sheet)

    def _postprocess_narration(
        self,
        raw_text: str,
        *,
        run_sheet: dict,
        secret_line: str,
        ending_meta: dict | None,
        scene_pressure: str | None,
        blocked_terms: list[str] | dict[str, str] | None = None,
    ) -> tuple[str, str | None, list[str]]:
        return self.narration_service.postprocess_narration(
            raw_text,
            run_sheet=run_sheet,
            secret_line=secret_line,
            ending_meta=ending_meta,
            scene_pressure=scene_pressure,
            blocked_terms=blocked_terms,
        )

    @staticmethod
    def _semantic_review_selected(room_id: int, turn_id: str) -> bool:
        """按 room_id+turn_id 稳定采样语义审核；关闭时保留注入 reviewer 的测试入口。"""
        if not bool(getattr(settings, "semantic_review_enabled", False)):
            return True
        rate = float(getattr(settings, "semantic_review_sample_rate", 1.0) or 0.0)
        if rate >= 1.0:
            return True
        if rate <= 0.0:
            return False
        digest = hashlib.sha256(
            f"{int(room_id)}:{str(turn_id or '')}".encode("utf-8")
        ).digest()
        bucket = int.from_bytes(digest[:8], "big") / float(1 << 64)
        return bucket < rate

    def _capture_turn_snapshot(
        self, session: Session, room: Room
    ) -> dict[str, Any]:
        return self.turn_settlement.capture_snapshot(session, room)
    def _restore_turn_snapshot(
        self, session: Session, room: Room, snapshot: dict[str, Any] | None
    ) -> None:
        self.turn_settlement.restore_snapshot(session, room, snapshot)
    def _append_invalid_turn_records(
        self,
        session: Session,
        room: Room,
        *,
        turn_id: str,
        phase: str,
        error: str,
        error_kind: str,
        visibility: str = "table",
    ) -> None:
        self.turn_settlement.append_invalid_turn_records(
            session,
            room,
            turn_id=turn_id,
            phase=phase,
            error=error,
            error_kind=error_kind,
            visibility=visibility,
        )
    def _runtime_guard_or_abort(
        self,
        runtime: ActionRuntimeHandle,
        node: str,
        *,
        session_id: int,
        profile_id: int | None,
        turn_snapshot: dict[str, Any] | None,
        turn_id: str,
        visibility: str = "table",
    ) -> SessionView | None:
        """节点边界检查取消/超时；命中时回滚本回合未完成副作用并返回视图。"""
        try:
            runtime.guard(node)
        except AgentRuntimeAborted as exc:
            return self._runtime_aborted_response(
                session_id,
                profile_id,
                turn_snapshot,
                turn_id=turn_id,
                phase=node,
                exc=exc,
                visibility=visibility,
            )
        return None

    def _runtime_aborted_response(
        self,
        session_id: int,
        profile_id: int | None,
        snapshot: dict[str, Any] | None,
        *,
        turn_id: str,
        phase: str,
        exc: AgentRuntimeAborted,
        visibility: str = "table",
    ) -> SessionView:
        """run 被取消/超时：恢复回合快照并记录审计，不推进房间剧情。"""
        error_kind = f"runtime_{exc.kind}"
        text_out = (
            "本回合处理超时，状态已恢复，请重试。"
            if exc.kind == "timeout"
            else "本回合已取消，状态已恢复。"
        )
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._restore_turn_snapshot(session, room, snapshot)
            self.repo.append_event(
                session,
                room,
                "system.message",
                "system",
                visibility,
                "system",
                None,
                {
                    "text": text_out,
                    "error_kind": error_kind,
                    "turn_id": turn_id,
                    "runtime_aborted": True,
                    "runtime_run_id": exc.run_id,
                    "runtime_node": exc.node or phase,
                },
            )
            self.repo.append_event(
                session,
                room,
                "turn.invalid",
                "dm",
                "dm",
                "system",
                None,
                {
                    "phase": phase,
                    "error_kind": error_kind,
                    "reason": str(exc.message or "")[:300],
                    "turn_id": turn_id,
                    "runtime_run_id": exc.run_id,
                    "runtime_node": exc.node or phase,
                },
                canon=False,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def _invalid_turn_response(
        self,
        session_id: int,
        profile_id: int | None,
        snapshot: dict[str, Any] | None,
        *,
        turn_id: str,
        phase: str,
        error: str,
        error_kind: str,
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._restore_turn_snapshot(session, room, snapshot)
            self._append_invalid_turn_records(
                session,
                room,
                turn_id=turn_id,
                phase=phase,
                error=error,
                error_kind=error_kind,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def _safe_respond(
        self, context: dict, fallback: str
    ) -> tuple[LLMResult, str | None]:
        """LLM 失败时降级为可读提示，避免接口 500 或只显示“……”."""
        try:
            return self.llm.respond(context), None
        except Exception as exc:  # 网络/配额/解析错误都不应打断房间
            error = str(exc)
            kind = self._llm_error_kind(error)
            return (
                LLMResult(
                    narration=self._llm_error_text(kind) or fallback,
                    tool_calls=[],
                    meta={"fallback": True, "error_kind": kind},
                ),
                error,
            )

    @staticmethod
    def _routing_snapshot(
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        previous_node_id: str | None,
        action: str,
        outcome: str | None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """只读快照：当前节点的候选路径与前置条件是否满足。"""
        return TurnSettlementService.routing_snapshot(
            run_sheet, state, previous_node_id, action, outcome
        )
    @staticmethod
    def _effect_chain_from_tool_results(
        tool_results: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """从工具结果里提取“提议 → 裁决”链，供调试快照归档。"""
        return TurnSettlementService.effect_chain_from_tool_results(tool_results)
    @staticmethod
    def _a2a_chain_from_tool_results(
        tool_results: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """收集同步 A2A 调用的请求/响应/反馈；异步任务看 a2a.* 事件。"""
        return TurnSettlementService.a2a_chain_from_tool_results(tool_results)
    @staticmethod
    def _prompt_sections(
        result: LLMResult | None, context: dict[str, Any]
    ) -> dict[str, Any]:
        """优先用模型客户端返回的分段估算；Mock 则只估算上下文。"""
        if result is not None:
            sections = (result.meta or {}).get("prompt_sections")
            if isinstance(sections, dict) and sections:
                return sections
        breakdown = context_sections(context)
        return {
            "system": {},
            "context": breakdown,
            "estimated_total": sum(breakdown.values()),
            "estimated_only": True,
        }

    @staticmethod
    def _usage_summary(*results: LLMResult | None) -> dict[str, int]:
        """汇总一次行动内多次 LLM 调用的 token；Mock 下全部为 0。"""
        summary = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        for result in results:
            if result is None:
                continue
            summary["calls"] += 1
            usage = result.usage or {}
            prompt = int(usage.get("prompt_tokens") or 0)
            completion = int(usage.get("completion_tokens") or 0)
            total = int(usage.get("total_tokens") or 0) or (prompt + completion)
            summary["prompt_tokens"] += prompt
            summary["completion_tokens"] += completion
            summary["total_tokens"] += total
        return summary

    def _extract_check_state(self, tool_results: list[dict]) -> tuple[str | None, str]:
        """从工具结果中提取检定四态；多检定取最坏状态作为叙事基调。"""
        return self.turn_settlement.extract_check_state(tool_results)
    def _previous_attempt(
        self, state: dict[str, Any], node_id: str | None, action: str
    ) -> str | None:
        """同一节点内，只要之前真的掷过骰，就拦截相似理由的重复尝试。"""
        return self.turn_settlement.previous_attempt(state, node_id, action)
    @staticmethod
    def _remember_attempt(
        state: dict[str, Any],
        node_id: str | None,
        action: str,
        narration: str,
        had_check: bool,
    ) -> None:
        TurnSettlementService.remember_attempt(
            state, node_id, action, narration, had_check
        )
    @staticmethod
    def _is_hint_sentence(sentence: str) -> bool:
        return NarrationService.is_hint_sentence(sentence)

    @classmethod
    def _split_trailing_hint(cls, text: str) -> tuple[str, str | None]:
        return NarrationService.split_trailing_hint(text)

    @staticmethod
    def _normalize_action(text: str) -> str:
        return NarrationService.normalize_action(text)

    @classmethod
    def _actions_similar(cls, first: str, second: str) -> bool:
        return NarrationService.actions_similar(first, second)

    @staticmethod
    def _npc_trust_delta(tool_results: list[dict]) -> int:
        """累计本回合 NPC 交涉带来的信任变化，用于区分“有收获”和空转。"""
        return TurnSettlementService.npc_trust_delta(tool_results)
    @staticmethod
    def _turn_progress(
        *,
        node_advanced: bool,
        ending_reached: bool,
        clues_gained: list[str],
        npc_trust_delta: int,
        check_state: str | None,
        fallback: bool,
        beat_progress: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把一回合压成玩家可读的进度标签，供消息气泡与诊断复用。"""
        return TurnSettlementService.turn_progress(
            node_advanced=node_advanced,
            ending_reached=ending_reached,
            clues_gained=clues_gained,
            npc_trust_delta=npc_trust_delta,
            check_state=check_state,
            fallback=fallback,
            beat_progress=beat_progress,
        )
    def _track_progress(
        self,
        session: Session,
        room: Room,
        previous_node_id: str | None,
        *,
        productive: bool = False,
    ) -> None:
        """维护卡关计时：节点推进则归零，否则累计交互轮次。"""
        self.turn_settlement.track_progress(
            session, room, previous_node_id, productive=productive
        )
    def _refusal_replan(
        self,
        session: Session,
        room: Room,
        state: dict,
        text: str,
        turn_id: str,
    ) -> dict[str, Any] | None:
        """把明确拒绝转成局部替代路线：物化 recovery 节点，保留原目标。"""
        return self.guidance.refusal_replan(session, room, state, text, turn_id)
    def _handle_explicit_refusal(
        self,
        session: Session,
        room: Room,
        member,
        profile,
        text: str,
        turn_id: str,
        normalized_input: str,
        selected_option: str | None,
        selected_index: int | None,
        client_elapsed_ms: int | None,
        edit_count: int,
        started_perf: float,
        previous_node_id: str | None,
        *,
        visibility: str = "table",
    ) -> SessionView:
        """玩家明确拒绝继续：第一次留在原地；连续两次进入保底结局。"""
        state = dict(room.state_json or {})
        refusal_count = int(state.get("refusal_count", 0) or 0) + 1
        state["refusal_count"] = refusal_count
        state["last_refusal_at"] = time.time()
        text_out = refusal_text()
        ended = False
        replan: dict[str, Any] | None = None
        # 只有房主/GM 有能力结束房间；其他玩家拒绝不改变房间状态。
        can_end = member.role in {"host", "gm"}

        if refusal_count < 2 or not can_end:
            replan = self._refusal_replan(session, room, state, text, turn_id)
            if replan:
                text_out = (
                    "你停下脚步，转身离开原来的路。旁边还有一条更窄的通道，"
                    "方向不变，但会多花一些时间。"
                )

        if refusal_count >= 2 and can_end:
            run_sheet = room.run_sheet_json or {}
            ending = next(
                (
                    item
                    for item in run_sheet.get("endings", [])
                    if item.get("guaranteed")
                ),
                None,
            ) or select_ending(run_sheet, state, "auto", text)
            if ending is not None:
                ended = True
                state["ending"] = ending.get("summary", "")
                state["ending_id"] = ending.get("id")
                state["ending_title"] = ending_title(ending)
                state["ending_kind"] = ending_kind(ending)
                state["ending_epilogue"] = ending.get("epilogue", "")
                state["ending_outcome"] = "refused"
                state["ending_outcome_source"] = "refusal"
                state["ending_check_result"] = None
                state["ending_choice_id"] = None
                state["ending_choice_source"] = "none"
                epilogue = str(state.get("ending_epilogue") or "").strip()
                text_out = f"你决定在这里停下。{state['ending']}".strip()
                if epilogue:
                    text_out = f"{text_out}\n\n{epilogue}"
                room.status = "ended"
                room.ended_at = utcnow()

        self.repo.update_state(session, room, state)
        if ended and room.status == "ended":
            self.memory_service.archive_room(session, room)
        self._track_progress(session, room, previous_node_id)
        self.repo.append_event(
            session,
            room,
            "player.refused",
            "table",
            "table",
            "player",
            member.id,
            {
                "count": refusal_count,
                "turn_id": turn_id,
                "ending_id": state.get("ending_id"),
                "can_end": can_end,
                "replan": replan or {},
            },
            canon=False,
        )
        self.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            visibility,
            "ai",
            None,
            {
                "text": text_out,
                "flagged": ["player_refusal"],
                "proposed": True,
                "turn_id": turn_id,
                **(
                    {"ending": True, "ending_id": state.get("ending_id")}
                    if ended
                    else {}
                ),
                "progress": {
                    "status": "detour" if replan else "flavor",
                    "label": (
                        "替代路线"
                        if replan
                        else ("玩家暂停" if not ended else "保底结局")
                    ),
                    "node_advanced": bool(replan),
                    "clues_gained": [],
                    "npc_trust_delta": 0,
                    "check_state": None,
                    "fallback": False,
                },
            },
            canon=False,
        )
        if ended:
            self.repo.append_event(
                session,
                room,
                "ending.guaranteed_entered",
                "system",
                "dm",
                "system",
                None,
                {
                    "ending_id": state.get("ending_id"),
                    "summary": state.get("ending", ""),
                    "outcome": "refused",
                    "reason": "player_refused",
                    "turn_id": turn_id,
                },
                canon=True,
            )
            self.item_settlement.settle(
                session, room, self._ruleset_for_room(session, room)
            )
        self.analytics.record_interaction(
            session,
            room,
            profile_id=member.profile_id,
            input_type=normalized_input,
            action_text=text,
            selected_option=selected_option,
            selected_index=selected_index,
            node_id=previous_node_id,
            decision_ms=client_elapsed_ms,
            client_decision_ms=client_elapsed_ms,
            edit_count=edit_count,
            response_ms=(time.perf_counter() - started_perf) * 1000,
            node_resolved=False,
            turn_id=turn_id,
        )
        guide_fields = self._guide_fields(state, previous_node_id)
        self.debug_snapshots.record(
            session,
            room,
            turn_id=turn_id,
            player_input=text,
            entry_kind="player_refusal",
            intent_label="refusal",
            intent_source="system",
            intent_confidence=1.0,
            intent_signals=["explicit_refusal"],
            current_node=state.get("current_node_id") or previous_node_id,
            routing_decision={
                "next": (replan or {}).get("recovery_node_id"),
                "source": "refusal_replan" if replan else "player_refusal",
                "ended": ended,
            },
            routing_reason="player_refused",
            guide_strategy=guide_fields["strategy"],
            guide_attempt_count=guide_fields["attempt_count"],
            final_narrative=text_out,
            ending_reachability=graph_snapshot(
                room.run_sheet_json,
                state.get("current_node_id") or previous_node_id,
                state,
            ),
            extra={
                "refusal_count": refusal_count,
                "ended": ended,
                "can_end": can_end,
                "ending_id": state.get("ending_id"),
                "replan": replan or {},
                "guide": guide_fields["extra"],
            },
        )
        return self._build_view(
            session, room, profile_id=profile.id if profile else None
        )

    def _ruleset_for_room(self, session: Session, room: Room):
        ruleset, _pack = self._resolve_room_ruleset(session, room)
        return ruleset

    def _soft_refuse(
        self,
        session: Session,
        room: Room,
        member,
        profile,
        text: str,
        turn_id: str,
        normalized_input: str,
        selected_option: str | None,
        selected_index: int | None,
        client_elapsed_ms: int | None,
        edit_count: int,
        started_perf: float,
        previous_node_id: str | None,
        *,
        visibility: str = "table",
    ) -> SessionView:
        """追问内核/破坏沉浸：不调用模型，用世界内软拒绝把注意力拉回场景。"""
        state = dict(room.state_json or {})
        scene = self.repo.get_scene(session, room.id)
        npc = pick_guidance_npc(room.run_sheet_json, state)
        refusal = soft_refusal_text(
            scene_name=scene.name if scene else "",
            npc_name=str((npc or {}).get("name") or ""),
        )
        state["clock_min"] = int(state.get("clock_min", 0)) + 1
        self.repo.update_state(session, room, state)
        self._track_progress(session, room, previous_node_id)
        self.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            visibility,
            "ai",
            None,
            {
                "text": refusal,
                "flagged": ["meta_probe"],
                "proposed": True,
                "turn_id": turn_id,
                "progress": {
                    "status": "flavor",
                    "label": "沉浸保护",
                    "node_advanced": False,
                    "clues_gained": [],
                    "npc_trust_delta": 0,
                    "check_state": None,
                    "fallback": False,
                },
            },
            canon=False,
        )
        self.repo.append_event(
            session,
            room,
            "narration.soft_refused",
            "system",
            "dm",
            "system",
            None,
            {"reason": "meta_probe", "turn_id": turn_id},
            canon=False,
        )
        self.analytics.record_interaction(
            session,
            room,
            profile_id=member.profile_id,
            input_type=normalized_input,
            action_text=text,
            selected_option=selected_option,
            selected_index=selected_index,
            node_id=previous_node_id,
            decision_ms=client_elapsed_ms,
            client_decision_ms=client_elapsed_ms,
            edit_count=edit_count,
            response_ms=(time.perf_counter() - started_perf) * 1000,
            node_resolved=False,
            turn_id=turn_id,
        )
        guide_fields = self._guide_fields(state, previous_node_id)
        self.debug_snapshots.record(
            session,
            room,
            turn_id=turn_id,
            player_input=text,
            entry_kind="soft_refusal",
            intent_label="meta_probe",
            intent_source="system",
            intent_confidence=1.0,
            intent_signals=["meta_probe"],
            current_node=previous_node_id,
            routing_decision={"next": None, "source": "soft_refusal"},
            routing_reason="meta_probe",
            guide_strategy=guide_fields["strategy"],
            guide_attempt_count=guide_fields["attempt_count"],
            final_narrative=refusal,
            ending_reachability=graph_snapshot(
                room.run_sheet_json, previous_node_id, state
            ),
            extra={
                "reason": "meta_probe",
                "soft_refusal": True,
                "guide": guide_fields["extra"],
            },
        )
        return self._build_view(
            session, room, profile_id=profile.id if profile else None
        )

    def _maybe_offer_hint(
        self,
        session: Session,
        room: Room,
        *,
        deviation: bool = False,
    ) -> dict[str, Any] | None:
        """偏离主线优先，卡关时间/轮次兜底；只发提示，不改状态机。"""
        return self.guidance.maybe_offer_hint(
            session, room, deviation=deviation
        )
    @staticmethod
    def _guide_fields(
        state: dict[str, Any] | None, node_id: str | None
    ) -> dict[str, Any]:
        """把内部引导状态压成快照字段；不含提示原文。"""
        return GuidanceCoordinator.guide_fields(state, node_id)
    def _can_resolve_node(
        self,
        ctx: GameContext,
        node_id: str,
        tool_results: list[dict],
        action: str,
    ) -> bool:
        return self.node_resolution.can_resolve_node(
            ctx, node_id, tool_results, action
        )

    def _fork_actor_context(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        action: str,
        state: dict[str, Any],
        *,
        turn_id: str = "",
    ) -> GameContext:
        member = self._select_action_member(session, room, profile_id)
        room_character = self._member_character(session, room, member)
        ruleset, pack = self._resolve_room_ruleset(session, room)
        return self._tool_context(
            session,
            room,
            member,
            ruleset,
            pack,
            room_character=room_character,
            action=" ".join(str(action or "").split()).strip(),
            turn_id=turn_id,
            visibility="table",
            state_override=state,
            scene_id="main",
        )

    def start_fork_branch(
        self,
        session_id: int,
        action: str,
        profile_id: int | None = None,
    ) -> SessionView:
        """玩家确认开启新走向（fork）：同一故事世界内生成新的主线方向并归档原主线。"""
        from app.application.dynamic_branch_service import DynamicBranchService
        from app.application.replan_service import is_dynamic_node, is_recovery_node
        from app.domain.dynamic_branch import (
            BRANCH_MODE_FORK,
            NEW_MAINLINE_MODES,
            active_branch,
            branch_room_count,
            normalize_branch_mode,
        )

        clean_action = " ".join(str(action or "").split()).strip()
        if not clean_action:
            raise GameError("BRANCH_ACTION_REQUIRED", "请描述新走向的方向", 400)
        if not settings.story_dynamic_branch_enabled:
            raise GameError("BRANCH_DISABLED", "动态分支能力未启用", 409)
        if not DynamicBranchService().available():
            raise GameError(
                "BRANCH_AGENT_UNAVAILABLE",
                "未配置真实分支模型，无法开启新走向",
                409,
            )
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_STATE_INVALID", "只有对局进行中才能开启新走向", 409)
            state = copy.deepcopy(room.state_json or {})
            from app.domain.story_chain import story_chain_policy

            policy = story_chain_policy(
                {
                    **state,
                    "story_source": state.get("story_source")
                    or getattr(room, "story_source", ""),
                }
            )
            if not policy.get("story_chain_allowed"):
                raise GameError(
                    str(
                        policy.get("story_chain_disabled_code")
                        or "STORY_CHAIN_DISABLED"
                    ),
                    str(
                        policy.get("story_chain_disabled_reason")
                        or "当前房间设置未开启新故事链路生成，可在房间设置中开启"
                    ),
                    409,
                )
            if state.get("ending_id"):
                raise GameError("ROOM_ENDED", "本局已经结束", 409)
            node_id = str(state.get("current_node_id") or "")
            if not node_id or node_id in (state.get("resolved_nodes") or []):
                raise GameError(
                    "BRANCH_NODE_INVALID", "当前没有可开启新走向的场景节点", 409
                )
            active = active_branch(state)
            nested_allowed = bool(
                active
                and normalize_branch_mode(active.get("mode")) in NEW_MAINLINE_MODES
                and node_id in set(active.get("node_ids") or [])
            )
            if active and not nested_allowed:
                raise GameError(
                    "BRANCH_ACTIVE", "已有进行中的动态分支或新走向", 409
                )
            max_rooms = max(0, int(settings.story_dynamic_branch_max_rooms or 0))
            if branch_room_count(state) >= max_rooms:
                raise GameError("BRANCH_LIMIT", "本局动态分支次数已达上限", 409)
            run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
            node = next(
                (
                    item
                    for item in (run_sheet.get("key_nodes") or [])
                    if isinstance(item, dict) and item.get("id") == node_id
                ),
                None,
            )
            if (
                not isinstance(node, dict)
                or is_recovery_node(node)
                or (is_dynamic_node(node) and not nested_allowed)
            ):
                raise GameError(
                    "BRANCH_NODE_INVALID", "当前节点不支持开启新走向", 409
                )
            turn_id = f"branch-{secrets.token_hex(4)}"
            ctx = self._fork_actor_context(
                session,
                room,
                profile_id,
                clean_action,
                state,
                turn_id=turn_id,
            )
            proposal = {
                "title": (clean_action[:24] or "新的走向").strip("。！？!?"),
                "summary": f"玩家开启新的主线走向：{clean_action[:100]}",
                "guidance": "沿新走向继续调查，直到收束为新结局。",
            }
            result = self.tools.execute(
                ctx,
                "resolve_node",
                {
                    "node_id": node_id,
                    "outcome": "pending",
                    "branch_only": True,
                    "branch_mode": BRANCH_MODE_FORK,
                    "force_new_branch": nested_allowed,
                    "dynamic_node": proposal,
                },
            )
            payload = result.get("result") if isinstance(result, dict) else None
            fork_error = ""
            if not result.get("ok") or not str(
                (payload or {}).get("next") or ""
            ):
                fork_error = str(result.get("error") or "无法开启新走向")
        if fork_error:
            raise GameError("BRANCH_FORK_FAILED", fork_error, 409)
        return self.get_session(session_id, profile_id=profile_id)

    def generate_story_chain_job(
        self,
        room_id: int,
        chain_id: str,
        action: str,
        profile_id: int | None = None,
        *,
        nested: bool = False,
        turn_id: str = "",
    ) -> dict:
        """异步任务执行：按主持触发的待生成链记录直接生成新故事链路。"""
        from app.application.dynamic_branch_service import DynamicBranchService
        from app.application.replan_service import is_recovery_node
        from app.domain.dynamic_branch import (
            BRANCH_MODE_FORK,
            NEW_MAINLINE_MODES,
            active_branch,
            normalize_branch_mode,
        )
        from app.domain.story_chain import get_chain, update_chain

        clean_action = " ".join(str(action or "").split()).strip()
        if not clean_action:
            raise GameError("BRANCH_ACTION_REQUIRED", "缺少新故事链路方向", 400)
        if not DynamicBranchService().available():
            raise GameError(
                "BRANCH_AGENT_UNAVAILABLE",
                "未配置真实分支模型，无法生成新故事链路",
                409,
            )
        with db_session() as session:
            room = self._require_room(session, room_id)
            if room.status != "playing":
                raise GameError("ROOM_STATE_INVALID", "只有对局进行中才能生成故事链路", 409)
            state = copy.deepcopy(room.state_json or {})
            from app.domain.story_chain import story_chain_policy

            policy = story_chain_policy(
                {
                    **state,
                    "story_source": state.get("story_source")
                    or getattr(room, "story_source", ""),
                }
            )
            if not policy.get("story_chain_allowed"):
                raise GameError(
                    str(
                        policy.get("story_chain_disabled_code")
                        or "STORY_CHAIN_DISABLED"
                    ),
                    str(
                        policy.get("story_chain_disabled_reason")
                        or "当前房间设置未开启新故事链路生成"
                    ),
                    409,
                )
            chain = get_chain(state, chain_id)
            if chain is None:
                raise GameError("CHAIN_NOT_FOUND", "待生成的故事链路不存在", 404)
            if str(chain.get("status") or "") not in {"generating", "failed"}:
                return {
                    "chain_id": chain_id,
                    "skipped": True,
                    "status": str(chain.get("status") or ""),
                }
            if str(chain.get("status") or "") == "failed":
                update_chain(state, chain_id, status="generating")
            node_id = str(state.get("current_node_id") or "")
            if not node_id:
                raise GameError("BRANCH_NODE_INVALID", "当前没有可开启链路的节点", 409)
            active = active_branch(state)
            if active:
                if not (
                    nested
                    and normalize_branch_mode(active.get("mode")) in NEW_MAINLINE_MODES
                    and node_id in set(active.get("node_ids") or [])
                ):
                    raise GameError(
                        "BRANCH_ACTIVE", "已有进行中的动态分支，无法生成新故事链路", 409
                    )
            elif nested:
                nested = False
            run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
            node = next(
                (
                    item
                    for item in (run_sheet.get("key_nodes") or [])
                    if isinstance(item, dict) and item.get("id") == node_id
                ),
                None,
            )
            if not isinstance(node, dict) or is_recovery_node(node):
                raise GameError("BRANCH_NODE_INVALID", "当前节点不支持生成故事链路", 409)
            target_profile = profile_id
            if target_profile is None:
                host_member = next(
                    (
                        member
                        for member in self.repo.list_members(session, room.id)
                        if member.profile_id is not None
                        and str(member.role or "") in {"host", "gm", "player"}
                    ),
                    None,
                )
                target_profile = getattr(host_member, "profile_id", None)
            turn = turn_id or f"chain-{secrets.token_hex(4)}"
            ctx = self._fork_actor_context(
                session,
                room,
                target_profile,
                clean_action,
                state,
                turn_id=turn,
            )
            proposal = {
                "title": (clean_action[:24] or "新的走向").strip("。！？!?"),
                "summary": f"主持判定触发新的故事链路：{clean_action[:100]}",
                "guidance": "沿新故事链路继续推进，直到收束为新结局。",
            }
            result = self.tools.execute(
                ctx,
                "resolve_node",
                {
                    "node_id": node_id,
                    "outcome": "pending",
                    "branch_only": True,
                    "branch_mode": BRANCH_MODE_FORK,
                    "force_new_branch": bool(nested),
                    "existing_chain_id": chain_id,
                    "dynamic_node": proposal,
                },
            )
            payload = result.get("result") if isinstance(result, dict) else None
            if not result.get("ok") or not str((payload or {}).get("next") or ""):
                raise GameError(
                    "BRANCH_FORK_FAILED",
                    str(result.get("error") or "无法生成新故事链路"),
                    409,
                )
            self.repo.append_event(
                session,
                room,
                "story.chain.ready",
                "table",
                "table",
                "system",
                None,
                {
                    "chain_id": chain_id,
                    "parent_chain_id": str(
                        (payload or {}).get("parent_chain_id") or ""
                    ),
                    "branch_id": str((payload or {}).get("branch_id") or ""),
                    "mode": "persistent",
                    "nested": bool(nested),
                    "play_mode": room_play_mode(room),
                    "quality_passed": True,
                    "turn_id": turn,
                },
                canon=True,
            )
            # 确保待生成链记录写入最新状态（工具已保存场景状态）。
            latest_state = copy.deepcopy(room.state_json or {})
            if not get_chain(latest_state, chain_id):
                self.repo.update_state(session, room, state)
        return {
            "chain_id": chain_id,
            "branch_id": str((payload or {}).get("branch_id") or ""),
            "next": str((payload or {}).get("next") or ""),
            "nested": bool(nested),
        }

    def end_fork_branch(
        self,
        session_id: int,
        action: str = "",
        profile_id: int | None = None,
    ) -> SessionView:
        """收束当前新走向：由动态分支 Agent 生成新的 generated 结局并结束本局。"""
        from app.application.dynamic_branch_service import DynamicBranchService
        from app.domain.dynamic_branch import (
            NEW_MAINLINE_MODES,
            active_branch,
            normalize_branch_mode,
        )

        clean_action = (
            " ".join(str(action or "").split()).strip()
            or "结束新走向，收束这一条新方向。"
        )
        if not settings.story_dynamic_branch_enabled:
            raise GameError("BRANCH_DISABLED", "动态分支能力未启用", 409)
        if not DynamicBranchService().available():
            raise GameError(
                "BRANCH_AGENT_UNAVAILABLE",
                "未配置真实分支模型，无法生成新走向结局",
                409,
            )
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_STATE_INVALID", "只有对局进行中才能收束新走向", 409)
            state = copy.deepcopy(room.state_json or {})
            from app.domain.story_chain import story_chain_policy

            policy = story_chain_policy(
                {
                    **state,
                    "story_source": state.get("story_source")
                    or getattr(room, "story_source", ""),
                }
            )
            if not policy.get("story_chain_allowed"):
                raise GameError(
                    str(
                        policy.get("story_chain_disabled_code")
                        or "STORY_CHAIN_DISABLED"
                    ),
                    str(
                        policy.get("story_chain_disabled_reason")
                        or "当前房间设置未开启新故事链路生成"
                    ),
                    409,
                )
            active = active_branch(state)
            if (
                active is None
                or normalize_branch_mode(active.get("mode"))
                not in NEW_MAINLINE_MODES
            ):
                raise GameError("BRANCH_NOT_FORK", "当前没有可收束的新走向", 409)
            node_id = str(state.get("current_node_id") or "")
            if node_id not in set(active.get("node_ids") or []):
                raise GameError(
                    "BRANCH_NODE_INVALID", "当前不在新走向节点上", 409
                )
            turn_id = f"branch-{secrets.token_hex(4)}"
            ctx = self._fork_actor_context(
                session,
                room,
                profile_id,
                clean_action,
                state,
                turn_id=turn_id,
            )
            result = self.tools.execute(
                ctx,
                "resolve_node",
                {
                    "node_id": node_id,
                    "outcome": "pending",
                    "fork_action": "end",
                },
            )
            ending_error = ""
            if not result.get("ok"):
                ending_error = str(result.get("error") or "新走向收束失败")
        if ending_error:
            raise GameError("BRANCH_ENDING_FAILED", ending_error, 409)
        return self.get_session(session_id, profile_id=profile_id)

    def cancel_pending_story_chain(
        self,
        session_id: int,
        profile_id: int | None = None,
    ) -> SessionView:
        """取消房间中尚未完成的异步故事链路生成任务。"""
        from sqlalchemy import select
        from app.domain.dynamic_branch import normalize_branch_mode
        from app.domain.story_chain import (
            CHAIN_MODE_PERSISTENT,
            finish_chain,
            list_chains,
        )
        from app.infrastructure.db.models import AgentJob

        cancelled_ids: list[str] = []
        with db_session() as session:
            room = self._require_room(session, session_id)
            state = copy.deepcopy(room.state_json or {})
            for chain in list_chains(state):
                if (
                    str(chain.get("status") or "") == "generating"
                    and str(chain.get("mode") or "") == CHAIN_MODE_PERSISTENT
                ):
                    chain_id = str(chain.get("chain_id") or "")
                    if not chain_id:
                        continue
                    finish_chain(
                        state,
                        chain_id,
                        status="cancelled",
                        summary="玩家取消了待生成的故事链路",
                    )
                    cancelled_ids.append(chain_id)
            if cancelled_ids:
                jobs = list(
                    session.scalars(
                        select(AgentJob).where(
                            AgentJob.room_id == room.id,
                            AgentJob.kind == "story_chain_generate",
                            AgentJob.status.in_(["pending", "processing"]),
                        )
                    ).all()
                )
                for job in jobs:
                    payload = job.payload_json or {}
                    if str(payload.get("chain_id") or "") in cancelled_ids:
                        job.status = "cancelled"
                        job.last_error = "cancelled by player"
                turn_token = f"branch-{secrets.token_hex(4)}"
                for chain_id in cancelled_ids:
                    self.repo.append_event(
                        session,
                        room,
                        "story.chain.cancelled",
                        "table",
                        "table",
                        "system",
                        None,
                        {
                            "chain_id": chain_id,
                            "reason": "cancelled_by_player",
                            "turn_id": turn_token,
                        },
                        canon=True,
                    )
                self.repo.update_state(session, room, state)
        return self.get_session(session_id, profile_id=profile_id)

    def rollback_fork_branch(
        self,
        session_id: int,
        profile_id: int | None = None,
    ) -> SessionView:
        """有限回滚新走向：仅在未获得分支线索/证据、未收束时恢复原主线方向。"""
        from app.domain.dynamic_branch import (
            active_branch,
            fork_rollback_status,
            normalize_branch_mode,
            rollback_branch,
        )

        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_STATE_INVALID", "只有对局进行中才能回滚", 409)
            state = copy.deepcopy(room.state_json or {})
            allowed, reason = fork_rollback_status(state)
            if not allowed:
                raise GameError(
                    "BRANCH_ROLLBACK_BLOCKED", reason or "当前无法回滚", 409
                )
            finished = rollback_branch(
                state, reason="玩家在产生不可逆结果前回滚新走向，恢复原主线方向。"
            )
            if finished is None:
                raise GameError("BRANCH_NOT_FORK", "当前没有可回滚的动态分支", 409)
            from app.domain.story_chain import finish_chain

            rollback_chain_id = str(finished.get("chain_id") or "")
            if rollback_chain_id:
                finish_chain(
                    state,
                    rollback_chain_id,
                    status="rolled_back",
                    summary=str(finished.get("summary") or ""),
                )
            turn_token = f"branch-{secrets.token_hex(4)}"
            self.repo.append_event(
                session,
                room,
                "story.branch.exited",
                "table",
                "table",
                "system",
                None,
                {
                    "branch_id": finished.get("branch_id"),
                    "mode": normalize_branch_mode(finished.get("mode")),
                    "role": str(finished.get("role") or ""),
                    "status": "rolled_back",
                    "anchor_node_id": finished.get("anchor_node_id"),
                    "next_node_id": str(state.get("current_node_id") or ""),
                    "turns": int(finished.get("turns") or 0),
                    "chain_id": rollback_chain_id,
                    "rolled_back_to_branch_id": str(
                        finished.get("rolled_back_to_branch_id") or ""
                    ),
                    "summary": finished.get("summary") or "",
                    "turn_id": turn_token,
                },
                canon=True,
            )
            if rollback_chain_id:
                self.repo.append_event(
                    session,
                    room,
                    "story.chain.completed",
                    "table",
                    "table",
                    "system",
                    None,
                    {
                        "chain_id": rollback_chain_id,
                        "status": "rolled_back",
                        "summary": finished.get("summary") or "",
                        "turn_id": turn_token,
                    },
                    canon=True,
                )
                try:
                    from app.application.story_chain_eval_platform import (
                        record_evaluation,
                    )
                    from app.domain.play_mode import (
                        room_play_mode as _resolve_play_mode,
                    )
                    from app.domain.story_chain import get_chain

                    rollback_chain = get_chain(state, rollback_chain_id) or {}
                    rollback_play_mode = _resolve_play_mode(
                        {
                            "play_mode": state.get("play_mode"),
                            "story_source": state.get("story_source")
                            or getattr(room, "story_source", ""),
                        }
                    )
                    discovered = [
                        item
                        for item in (finished.get("branch_facts") or [])
                        if isinstance(item, dict) and item.get("discovered")
                    ]
                    record_evaluation(
                        session,
                        room_id=room.id,
                        chain_id=rollback_chain_id,
                        report={
                            "schema_version": "story_chain_evaluation.v1",
                            "stage": "rollback",
                            "mode": "rolled_back",
                            "play_mode": rollback_play_mode,
                            "role_visibility_policy": str(
                                rollback_chain.get("role_visibility_policy")
                                or ""
                            ),
                            "passed": not discovered,
                            "score": None,
                            "hard_gate_failed": (
                                ["story_chain.rollback_after_irreversible"]
                                if discovered
                                else []
                            ),
                            "issues": [],
                            "llm": {},
                            "rollback_checks": {
                                "no_discovered_branch_facts": not discovered,
                                "overlay_cleaned": True,
                                "parent_chain_restored": bool(
                                    finished.get("rolled_back_to_branch_id")
                                ),
                                "nested": bool(
                                    finished.get("rolled_back_to_branch_id")
                                ),
                            },
                        },
                        parent_chain_id=str(
                            rollback_chain.get("parent_chain_id") or ""
                        ),
                        depth=int(rollback_chain.get("depth") or 0),
                        mode="rolled_back",
                        play_mode=rollback_play_mode,
                        role_visibility_policy=str(
                            rollback_chain.get("role_visibility_policy") or ""
                        ),
                        source="runtime_rollback",
                    )
                except Exception:  # noqa: BLE001 - 评测入库失败不阻断回滚
                    pass
            self.repo.update_state(session, room, state)
        return self.get_session(session_id, profile_id=profile_id)

    def _maybe_enter_offpath_branch(
        self,
        session_id: int,
        profile_id: int | None,
        tool_results: list[dict],
        action: str,
        *,
        turn_id: str = "",
        visibility: str = "table",
        member_id: int | None = None,
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
    ) -> list[dict]:
        """GM 未处理离题行动时的确定性分支入口；失败不阻断普通回合。"""
        if any(
            item.get("tool") == "resolve_node" and item.get("ok")
            for item in tool_results
        ):
            return tool_results
        if not settings.story_dynamic_branch_enabled:
            return tool_results
        from app.application.dynamic_branch_service import (
            DynamicBranchService,
            is_offpath_action,
        )
        from app.domain.dynamic_branch import active_branch, branch_room_count
        from app.application.replan_service import is_dynamic_node, is_recovery_node
        from app.domain.session_overlay import effective_run_sheet

        branch_service = DynamicBranchService()
        if not branch_service.available():
            return tool_results
        try:
            with db_session() as session:
                room = self._require_room(session, session_id)
                if room.status != "playing":
                    return tool_results
                state = dict(
                    state_override
                    if state_override is not None
                    else (room.state_json or {})
                )
                if state.get("ending_id") or active_branch(state):
                    return tool_results
                from app.domain.story_chain import temporary_branch_enabled

                if not temporary_branch_enabled(
                    {
                        **state,
                        "story_source": state.get("story_source")
                        or getattr(room, "story_source", ""),
                    }
                ):
                    return tool_results
                node_id = str(state.get("current_node_id") or "")
                if not node_id or node_id in (state.get("resolved_nodes") or []):
                    return tool_results
                run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
                node = next(
                    (
                        item
                        for item in (run_sheet.get("key_nodes") or [])
                        if isinstance(item, dict) and item.get("id") == node_id
                    ),
                    None,
                )
                if (
                    not isinstance(node, dict)
                    or is_recovery_node(node)
                    or is_dynamic_node(node)
                ):
                    return tool_results
                intent_label = classify_intent(action).label
                if not is_offpath_action(action, node, intent_label):
                    return tool_results
                max_rooms = max(
                    0, int(settings.story_dynamic_branch_max_rooms or 0)
                )
                if branch_room_count(state) >= max_rooms:
                    return tool_results
                dynamic_count = len(
                    [
                        item
                        for item in (run_sheet.get("key_nodes") or [])
                        if isinstance(item, dict) and is_dynamic_node(item)
                    ]
                )
                if int(settings.story_dynamic_node_max or 0) >= 0 and dynamic_count >= int(
                    settings.story_dynamic_node_max or 0
                ):
                    return tool_results
                member = self._select_action_member(
                    session, room, profile_id, member_id
                )
                room_character = self._member_character(session, room, member)
                ruleset, pack = self._resolve_room_ruleset(session, room)
                clean_action = " ".join(str(action or "").split()).strip()
                proposal = {
                    "title": (clean_action[:24] or "临时探索").strip("。！？!?"),
                    "summary": f"玩家暂时离开主线：{clean_action[:100]}",
                    "guidance": "在临时场景确认情况后回到当前主线。",
                }
                ctx = self._tool_context(
                    session,
                    room,
                    member,
                    ruleset,
                    pack,
                    room_character=room_character,
                    action=action,
                    turn_id=turn_id,
                    visibility=visibility,
                    state_override=state_override,
                    scene_id=scene_id,
                )
                result = self.tools.execute(
                    ctx,
                    "resolve_node",
                    {
                        "node_id": node_id,
                        "outcome": "pending",
                        "branch_only": True,
                        "dynamic_node": proposal,
                    },
                )
            if result.get("ok"):
                return [
                    *tool_results,
                    {
                        "tool": "resolve_node",
                        "ok": True,
                        "result": result.get("result") or {},
                        "error": result.get("error"),
                        "code": result.get("code"),
                        "policy": result.get("policy"),
                        "auto": True,
                        "branch_only": True,
                    },
                ]
        except Exception:
            return tool_results
        return tool_results

    def _auto_resolve_before_narration(
        self,
        session_id: int,
        profile_id: int | None,
        tool_results: list[dict],
        action: str,
        *,
        visibility: str = "table",
        member_id: int | None = None,
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        choice: str | None = None,
    ) -> dict | None:
        """在叙事前执行节点兜底，保证结局/推进能进入本轮叙事。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_action_member(session, room, profile_id, member_id)
            room_character = self._member_character(session, room, member)
            check_state, _ = self._extract_check_state(tool_results)
            return self._auto_resolve_current_node(
                session,
                room,
                member,
                room_character,
                tool_results,
                check_state,
                action=action,
                visibility=visibility,
                state_override=state_override,
                scene_id=scene_id,
                choice=choice,
            )

    def _auto_resolve_current_node(
        self,
        session: Session,
        room: Room,
        member,
        room_character,
        tool_results: list[dict],
        check_state: str | None,
        action: str = "",
        *,
        visibility: str = "table",
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        choice: str | None = None,
    ) -> dict | None:
        return self.node_resolution.auto_resolve_current_node(
            session,
            room,
            member,
            room_character,
            tool_results,
            check_state,
            action=action,
            visibility=visibility,
            state_override=state_override,
            scene_id=scene_id,
            choice=choice,
        )

    def _node_check_relevant(self, node: dict, tool_results: list[dict]) -> bool:
        return self.node_resolution.node_check_relevant(node, tool_results)

    def _is_deviation(
        self,
        room: Room,
        state: dict,
        action: str,
        intent_label: str,
        node_advanced: bool,
    ) -> bool:
        return self.node_resolution.is_deviation(
            room, state, action, intent_label, node_advanced
        )

    @staticmethod
    def _action_mentions_node(action: str, node: dict) -> bool:
        return NodeResolutionService.action_mentions_node(action, node)

    def _tool_context(
        self,
        session: Session,
        room: Room,
        member,
        ruleset: RuleSet,
        pack: ContentPack | None,
        room_character=None,
        action: str = "",
        turn_id: str = "",
        visibility: str = "table",
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        phase: str = "tool_loop",
        agent_id: str = "host_agent",
        confirmation_confirmed: bool = True,
        trace_id: str = "",
    ) -> GameContext:
        room_character = room_character or self._member_character(session, room, member)
        scene = self.repo.get_scene(session, room.id)
        if room_character is None or scene is None:
            raise GameError("ROOM_STATE_INVALID", "房间状态不完整", 409)
        overlay_state = (
            state_override if state_override is not None else (room.state_json or {})
        )
        runtime_run_sheet = effective_run_sheet(
            room.run_sheet_json or {}, overlay_state
        )
        return GameContext(
            session=session,
            room=room,
            member=member,
            room_character=room_character,
            scene=scene,
            run_sheet=runtime_run_sheet,
            ruleset=ruleset,
            pack=pack,
            action=action,
            turn_id=turn_id,
            visibility=visibility,
            state=state_override,
            scene_id=scene_id,
            shared_state=dict(room.state_json or {}),
            agent_id=agent_id,
            phase=phase,
            confirmation_confirmed=confirmation_confirmed,
            trace_id=trace_id or current_trace_id(),
        )

    @staticmethod
    def _solo_scene_clone(shared: dict[str, Any]) -> dict[str, Any]:
        keep = (
            "current_node_id",
            "resolved_nodes",
            "clues",
            "node_beats",
            "clock_min",
            "flags",
            "node_outcomes",
            "failed_nodes",
            "npc_trust",
            "npc_trust_last",
            "npc_trust_rev",
            "npc_trust_seq",
            "lifecycle",
        )
        return {key: copy.deepcopy(shared.get(key)) for key in keep if key in shared}

    def _ensure_solo_scene(
        self,
        shared: dict[str, Any],
        room: Room,
        profile_id: int,
        *,
        join_scene_id: str | None = None,
        scene_json: dict[str, Any] | None = None,
        participant_name: str = "",
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """返回 (scene_id, scene_state, 更新后的 room state)。"""
        scenes = dict(shared.get("scene_states") or {})
        membership = dict(shared.get("scene_membership") or {})
        if join_scene_id:
            scene = scenes.get(join_scene_id)
            if not isinstance(scene, dict) or not isinstance(scene.get("state"), dict):
                raise GameError("SCENE_NOT_FOUND", "分头场景不存在", 404)
            current = str(membership.get(str(profile_id)) or "")
            if current and current != join_scene_id:
                shared = self._merge_solo_scene(shared, profile_id)
                scenes = dict(shared.get("scene_states") or {})
                membership = dict(shared.get("scene_membership") or {})
                scene = dict(scenes.get(join_scene_id) or scene)
            participants = [int(item) for item in (scene.get("participants") or [])]
            if profile_id not in participants:
                participants.append(profile_id)
            scene["participants"] = participants
            turn_order = [
                int(item) for item in (scene.get("turn_order") or participants)
            ]
            if profile_id not in turn_order:
                turn_order.append(profile_id)
            scene["turn_order"] = turn_order
            # 新加入者获得发言/行动权，避免加入后必须等一整轮。
            scene["turn_index"] = turn_order.index(profile_id)
            scene["turn_started_at"] = time.time()
            scene["turn_timeout_extended"] = False
            scene_map = dict(scene.get("map") or {})
            tokens = list(scene_map.get("tokens") or [])
            token_id = f"profile_{profile_id}"
            if not any(token.get("id") == token_id for token in tokens):
                tokens.append(
                    {
                        "id": token_id,
                        "name": participant_name or "玩家",
                        "position": str(scene.get("scene_id") or ""),
                        "visible": True,
                    }
                )
            scene_map["tokens"] = tokens
            scene["map"] = scene_map
            scenes[join_scene_id] = scene
            membership[str(profile_id)] = join_scene_id
            shared["scene_states"] = scenes
            shared["scene_membership"] = membership
            positions = dict(shared.get("solo_positions") or {})
            positions[str(profile_id)] = scene.get("scene_id", "")
            shared["solo_positions"] = positions
            return join_scene_id, dict(scene["state"]), shared
        scene_id = str(membership.get(str(profile_id)) or "")
        scene = scenes.get(scene_id) if scene_id else None
        if isinstance(scene, dict) and isinstance(scene.get("state"), dict):
            return scene_id, dict(scene["state"]), shared
        scene_id = f"solo:{profile_id}:{secrets.token_hex(2)}"
        state = self._solo_scene_clone(shared)
        node_id = str(state.get("current_node_id") or "")
        node = next(
            (
                item
                for item in (room.run_sheet_json or {}).get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        scene_position = str((node or {}).get("scene_id") or "")
        base_map = scene_json or {}
        scene_zones = copy.deepcopy(base_map.get("zones") or [])
        for zone in scene_zones:
            if zone.get("id") == scene_position:
                zone["visible"] = True
        scenes[scene_id] = {
            "id": scene_id,
            "kind": "solo",
            "participants": [profile_id],
            "turn_order": [profile_id],
            "turn_index": 0,
            "turn_started_at": time.time(),
            "turn_timeout_extended": False,
            "scene_id": scene_position,
            "created_at": utcnow().isoformat(),
            "state": state,
            # 分头场景拥有独立地图实体：自己的区域可见性与参与者 token。
            "map": {
                "zones": scene_zones,
                "tokens": [
                    {
                        "id": f"profile_{profile_id}",
                        "name": participant_name or "玩家",
                        "position": scene_position,
                        "visible": True,
                    }
                ],
                "grid": copy.deepcopy(base_map.get("grid")),
            },
        }
        membership[str(profile_id)] = scene_id
        positions = dict(shared.get("solo_positions") or {})
        positions[str(profile_id)] = scenes[scene_id]["scene_id"]
        shared["scene_states"] = scenes
        shared["scene_membership"] = membership
        shared["solo_positions"] = positions
        return scene_id, state, shared

    def _merge_solo_scene(
        self, shared: dict[str, Any], profile_id: int
    ) -> dict[str, Any]:
        """归队：把单独场景发现并入队伍线索，然后删除场景。"""
        membership = dict(shared.get("scene_membership") or {})
        scenes = dict(shared.get("scene_states") or {})
        scene_id = str(membership.pop(str(profile_id), "") or "")
        if not scene_id:
            return shared
        scene = dict(scenes.get(scene_id) or {})
        participants = [
            item for item in (scene.get("participants") or []) if item != profile_id
        ]
        order = [
            int(item)
            for item in (scene.get("turn_order") or [])
            if int(item) != int(profile_id)
        ]
        if participants:
            scene["participants"] = participants
            scene["turn_order"] = order
            if order:
                scene["turn_index"] = int(scene.get("turn_index", 0) or 0) % len(order)
            scene_map = dict(scene.get("map") or {})
            scene_map["tokens"] = [
                token
                for token in (scene_map.get("tokens") or [])
                if token.get("id") != f"profile_{profile_id}"
            ]
            scene["map"] = scene_map
            scenes[scene_id] = scene
        else:
            scenes.pop(scene_id, None)
        scene_state = scene.get("state") or {}
        shared_clues = list(shared.get("clues") or [])
        for clue_id in scene_state.get("clues") or []:
            if clue_id not in shared_clues:
                shared_clues.append(clue_id)
        shared["clues"] = shared_clues
        # 钩子属于角色状态：单独行动里触发/处理的钩子必须带回主线，
        # 否则玩家归队后救援记录和延迟后果会凭空消失。
        for key in ("hook_events_fired", "hook_followups_fired"):
            merged = list(
                dict.fromkeys([*(shared.get(key) or []), *(scene_state.get(key) or [])])
            )
            if merged:
                shared[key] = merged
        for key in ("hook_status", "hook_resolutions", "hook_meta"):
            merged_map = dict(shared.get(key) or {})
            merged_map.update(scene_state.get(key) or {})
            if merged_map:
                shared[key] = merged_map
        pending_by_id: dict[str, dict[str, Any]] = {}
        for item in [
            *(shared.get("hook_pending") or []),
            *(scene_state.get("hook_pending") or []),
        ]:
            if isinstance(item, dict) and item.get("id"):
                pending_by_id[str(item["id"])] = item
        if pending_by_id:
            shared["hook_pending"] = list(pending_by_id.values())
        # NPC 信任是共享关系：单独场景里谈成的关系要带回主线。
        # 用 npc_trust_last 判断哪一边更新，避免旧副本覆盖主线后来发生的变化。
        shared_trust = dict(shared.get("npc_trust") or {})
        shared_last = dict(shared.get("npc_trust_last") or {})
        shared_rev = dict(shared.get("npc_trust_rev") or {})
        scene_trust = dict(scene_state.get("npc_trust") or {})
        scene_last = dict(scene_state.get("npc_trust_last") or {})
        scene_rev = dict(scene_state.get("npc_trust_rev") or {})
        shared_flags = set(shared.get("flags") or [])
        scene_flags = {str(flag) for flag in (scene_state.get("flags") or [])}
        for npc_id, value in scene_trust.items():
            scene_version = (
                int(scene_last.get(npc_id) or 0),
                int(scene_rev.get(npc_id) or 0),
            )
            shared_version = (
                int(shared_last.get(npc_id) or 0),
                int(shared_rev.get(npc_id) or 0),
            )
            if scene_version > shared_version or (
                npc_id not in shared_trust and scene_version >= shared_version
            ):
                shared_trust[npc_id] = value
                shared_last[npc_id] = scene_version[0]
                shared_rev[npc_id] = scene_version[1]
                betray_flag = f"npc_betrayed:{npc_id}"
                if betray_flag not in scene_flags:
                    shared_flags.discard(betray_flag)
        solo_flags = [
            flag
            for flag in scene_flags
            if flag.startswith("hook") or flag.startswith("npc_")
        ]
        if solo_flags:
            shared_flags.update(solo_flags)
        if shared_trust:
            shared["npc_trust"] = shared_trust
        if shared_last:
            shared["npc_trust_last"] = shared_last
        if shared_rev:
            shared["npc_trust_rev"] = shared_rev
        shared["npc_trust_seq"] = max(
            int(shared.get("npc_trust_seq", 0) or 0),
            int(scene_state.get("npc_trust_seq", 0) or 0),
        )
        if shared.get("flags") is not None or solo_flags:
            shared["flags"] = sorted(shared_flags)
        shared["scene_membership"] = membership
        shared["scene_states"] = scenes
        positions = dict(shared.get("solo_positions") or {})
        positions.pop(str(profile_id), None)
        shared["solo_positions"] = positions
        return shared

    @staticmethod
    def _turn_member_name(session: Session, room_id: int, member_id: int) -> str:
        from app.infrastructure.db.models import RoomCharacter, RoomMember

        member = session.get(RoomMember, int(member_id))
        if member is None:
            return "同伴"
        room_character = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == member.id,
            )
        )
        if room_character is not None:
            name = str((room_character.state_json or {}).get("name") or "")
            if name:
                return name
        return "同伴"

    def _advance_main_turn(self, session: Session, room: Room) -> None:
        state = dict(room.state_json or {})
        raw_order = [int(item) for item in (state.get("turn_order") or [])]
        order: list[int] = []
        for member_id in raw_order:
            row = session.get(RoomMember, member_id)
            if row is not None and not row.is_ai:
                order.append(member_id)
        if not order:
            state.pop("turn_order", None)
            state.pop("turn_index", None)
            state.pop("turn_member_id", None)
            state.pop("turn_member_name", None)
            self.repo.update_state(session, room, state)
            return
        current_turn = int(state.get("turn_member_id") or 0)
        if current_turn in order:
            index = (order.index(current_turn) + 1) % len(order)
        else:
            index = (int(state.get("turn_index", 0) or 0) + 1) % len(order)
        state["turn_order"] = order
        state["turn_index"] = index
        state["turn_member_id"] = order[index]
        state["turn_member_name"] = self._turn_member_name(
            session, room.id, order[index]
        )
        state["turn_started_at"] = time.time()
        state["turn_timeout_extended"] = False
        self.repo.update_state(session, room, state)

    def _advance_scene_turn(self, session: Session, room: Room, scene_id: str) -> None:
        shared = dict(room.state_json or {})
        scenes = dict(shared.get("scene_states") or {})
        scene = dict(scenes.get(scene_id) or {})
        order = [int(item) for item in (scene.get("turn_order") or [])]
        if not order:
            return
        index = int(scene.get("turn_index", 0) or 0)
        scene["turn_index"] = (index + 1) % len(order)
        scene["turn_started_at"] = time.time()
        scene["turn_timeout_extended"] = False
        scenes[scene_id] = scene
        shared["scene_states"] = scenes
        self.repo.update_state(session, room, shared)

    def _sync_shared_npc_trust(
        self,
        scene_state: dict[str, Any],
        shared_state: dict[str, Any],
    ) -> bool:
        """把主线更新过的 NPC 关系同步进单独场景视图。

        单独场景不自己跑衰减；它只在行动前接收主线已经结算的结果。
        反向覆盖由归队时的 ``_merge_solo_scene`` 负责。
        """
        shared_trust = dict(shared_state.get("npc_trust") or {})
        shared_last = dict(shared_state.get("npc_trust_last") or {})
        shared_rev = dict(shared_state.get("npc_trust_rev") or {})
        scene_trust = dict(scene_state.get("npc_trust") or {})
        scene_last = dict(scene_state.get("npc_trust_last") or {})
        scene_rev = dict(scene_state.get("npc_trust_rev") or {})
        changed = False
        scene_flags = set(scene_state.get("flags") or [])
        shared_flags = set(shared_state.get("flags") or [])
        for npc_id, value in shared_trust.items():
            shared_version = (
                int(shared_last.get(npc_id) or 0),
                int(shared_rev.get(npc_id) or 0),
            )
            scene_version = (
                int(scene_last.get(npc_id) or 0),
                int(scene_rev.get(npc_id) or 0),
            )
            if shared_version <= scene_version:
                continue
            scene_trust[npc_id] = value
            scene_last[npc_id] = shared_version[0]
            scene_rev[npc_id] = shared_version[1]
            betray_flag = f"npc_betrayed:{npc_id}"
            # 主线已修复的背叛，单独场景视图也要解除。
            if betray_flag not in shared_flags:
                scene_flags.discard(betray_flag)
            changed = True
        if changed:
            scene_state["npc_trust"] = scene_trust
            scene_state["npc_trust_last"] = scene_last
            scene_state["npc_trust_rev"] = scene_rev
            scene_state["npc_trust_seq"] = max(
                int(scene_state.get("npc_trust_seq", 0) or 0),
                int(shared_state.get("npc_trust_seq", 0) or 0),
            )
            if scene_state.get("flags") is not None or scene_flags:
                scene_state["flags"] = sorted(scene_flags)
        return changed

    def _process_npc_events(
        self,
        session: Session,
        room: Room,
        state: dict[str, Any],
        *,
        member=None,
        actor_character=None,
        scene_id: str = "main",
        visibility: str = "table",
    ) -> list[dict[str, Any]]:
        """按世界时钟触发 NPC 主动事件；事件条件来自 run_sheet。"""
        events = (room.run_sheet_json or {}).get("npc_events")
        if not isinstance(events, list):
            return []
        world_clock = int(state.get("world_clock_min", 0) or 0)
        trust_map = dict(state.get("npc_trust") or {})
        npc_names = {
            str(npc.get("id")): str(npc.get("name") or npc.get("id"))
            for npc in (room.run_sheet_json or {}).get("npcs") or []
            if isinstance(npc, dict) and npc.get("id")
        }
        fired = {str(item) for item in (state.get("npc_events_fired") or [])}
        changed = False
        result: list[dict[str, Any]] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            if not event_id or event_id in fired:
                continue
            if int(event.get("at_world_minutes") or 0) > world_clock:
                continue
            npc_id = str(event.get("npc_id") or "")
            trust = int(trust_map.get(npc_id) or 0)
            minimum = event.get("min_trust")
            maximum = event.get("max_trust")
            if minimum is not None and trust < int(minimum):
                continue
            if maximum is not None and trust > int(maximum):
                continue
            if event.get("condition") is not None and not condition_matches(
                event.get("condition"), state, "auto"
            ):
                continue
            npc_name = npc_names.get(npc_id, npc_id)
            text = (
                str(event.get("text") or "")
                .replace("{npc}", npc_name)
                .replace("{trust}", trust_label(trust))
            )
            flags = set(state.get("flags") or [])
            for flag in event.get("flags") or []:
                flags.add(str(flag))
            state["flags"] = sorted(flags)
            npc_positions = dict(state.get("npc_positions") or {})
            move = event.get("move_npc")
            if isinstance(move, dict) and move.get("zone_id"):
                npc_positions[npc_id] = str(move["zone_id"])
            state["npc_positions"] = npc_positions
            visible_zones = list(state.get("visible_zones") or [])
            for zone in event.get("reveal_zones") or []:
                if str(zone) not in visible_zones:
                    visible_zones.append(str(zone))
            state["visible_zones"] = visible_zones
            granted_item: dict[str, Any] | None = None
            grant = event.get("grant_item")
            if isinstance(grant, dict) and grant.get("name"):
                if member is not None and actor_character is not None:
                    ruleset, pack = self._resolve_room_ruleset(session, room)
                    ctx = self._tool_context(
                        session,
                        room,
                        member,
                        ruleset,
                        pack,
                        room_character=actor_character,
                        state_override=state,
                        scene_id=scene_id,
                        visibility=visibility,
                    )
                    target = str(grant.get("target_container") or "personal")
                    item_args = {
                        "item_type": grant.get("item_type")
                        or ("key_item" if target == "public" else "session_item"),
                        "target_container": target,
                        "name": grant.get("name"),
                        "description": grant.get("description"),
                        "uses": grant.get("uses", 1),
                        "node_id": grant.get("node_id") or state.get("current_node_id"),
                        "clue_id": grant.get("clue_id"),
                        "source_type": "npc_event",
                        "source_id": event_id,
                    }
                    if target == "personal":
                        item_args["recipient_profile_id"] = member.profile_id
                    try:
                        granted_item = self.tools._handle_grant_item(
                            ctx, item_args
                        ).get("item")
                    except Exception as exc:
                        self.repo.append_event(
                            session,
                            room,
                            "npc.event.item_failed",
                            "dm",
                            "dm",
                            "system",
                            None,
                            {
                                "event_id": event_id,
                                "grant": grant,
                                "reason": str(exc)[:300],
                            },
                        )
            fired.add(event_id)
            state["npc_events_fired"] = sorted(fired)
            changed = True
            payload = {
                "id": event_id,
                "npc_id": npc_id,
                "npc_name": npc_name,
                "trust": trust,
                "text": text,
                "world_clock_min": world_clock,
                "npc_position": npc_positions.get(npc_id),
                "revealed_zones": list(event.get("reveal_zones") or []),
                "granted_item": granted_item,
            }
            result.append(payload)
            self.repo.append_event(
                session,
                room,
                "npc.event",
                "dm",
                "dm",
                "system",
                None,
                payload,
            )
            if text:
                self.repo.append_event(
                    session,
                    room,
                    "system.message",
                    "table",
                    "table",
                    "system",
                    None,
                    {"text": text, "npc_event": event_id},
                )
        if changed:
            self._save_scope_state(session, room, "main", state)
        return result

    def _process_npc_trust_decay(
        self,
        session: Session,
        room: Room,
        state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """按世界时钟让无人维护的 NPC 关系自然冷却。

        衰减规则完全来自 run_sheet 的 ``npc_trust_policy``；没有配置就
        不衰减，避免所有故事被同一条硬编码规则影响。
        """
        policy = (room.run_sheet_json or {}).get("npc_trust_policy")
        if not isinstance(policy, dict):
            return []
        after_minutes = int(policy.get("decay_after_world_minutes") or 0)
        if after_minutes <= 0:
            return []
        step = max(1, int(policy.get("decay_amount") or 1))
        world_clock = int(state.get("world_clock_min", 0) or 0)
        trust_map = dict(state.get("npc_trust") or {})
        last_map = dict(state.get("npc_trust_last") or {})
        npc_names = {
            str(npc.get("id")): str(npc.get("name") or npc.get("id"))
            for npc in (room.run_sheet_json or {}).get("npcs") or []
            if isinstance(npc, dict) and npc.get("id")
        }
        decay_text = str(policy.get("decay_text") or "")
        betrayal_policy = (
            policy.get("betrayal") if isinstance(policy.get("betrayal"), dict) else {}
        )
        changed = False
        fired: list[dict[str, Any]] = []
        for npc_id, npc_name in npc_names.items():
            current = int(trust_map.get(npc_id) or 0)
            last = last_map.get(npc_id)
            if last is None:
                # 只有已经建立过关系（trust > 0）的 NPC 才开始计时。
                if current > 0:
                    last_map[npc_id] = world_clock
                    changed = True
                continue
            if current <= 0:
                # 已经冷淡到底：不继续扣负数，只把计时对齐当前时刻。
                if int(last) != world_clock:
                    last_map[npc_id] = world_clock
                    changed = True
                continue
            elapsed = world_clock - int(last)
            intervals = elapsed // after_minutes
            if intervals <= 0:
                continue
            after = max(0, current - intervals * step)
            last_map[npc_id] = int(last) + intervals * after_minutes
            if after == current:
                continue
            trust_map[npc_id] = after
            state["npc_trust_seq"] = int(state.get("npc_trust_seq", 0) or 0) + 1
            rev_map = dict(state.get("npc_trust_rev") or {})
            rev_map[npc_id] = int(state["npc_trust_seq"])
            state["npc_trust_rev"] = rev_map
            changed = True
            payload = {
                "npc_id": npc_id,
                "npc_name": npc_name,
                "trust_before": current,
                "trust_after": after,
                "world_clock_min": world_clock,
            }
            fired.append(payload)
            self.repo.append_event(
                session,
                room,
                "npc.trust_decayed",
                "dm",
                "dm",
                "system",
                None,
                payload,
            )
            if after == 0 and betrayal_policy.get("on_trust_zero"):
                flags = set(state.get("flags") or [])
                flags.add(f"npc_betrayed:{npc_id}")
                state["flags"] = sorted(flags)
                self.repo.append_event(
                    session,
                    room,
                    "npc.betrayed",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {"npc_id": npc_id, "reason": "trust_zero"},
                )
            if decay_text:
                text = decay_text.replace("{npc}", npc_name).replace(
                    "{trust}", trust_label(after)
                )
                self.repo.append_event(
                    session,
                    room,
                    "system.message",
                    "table",
                    "table",
                    "system",
                    None,
                    {"text": text, "npc_trust_decayed": npc_id},
                )
            behavior = behavior_for_trust(after, policy)
            behavior_map = dict(state.get("npc_behavior") or {})
            next_id = str((behavior or {}).get("id") or "")
            behavior_changed = next_id != behavior_map.get(npc_id)
            if behavior is None:
                behavior_map.pop(npc_id, None)
            else:
                behavior_map[npc_id] = next_id
            behavior_flags = set(state.get("flags") or [])
            behavior_flags -= all_behavior_flag_names(policy, npc_id)
            if behavior is not None:
                behavior_flags |= behavior_flag_names(npc_id, behavior)
            state["flags"] = sorted(behavior_flags)
            if behavior_changed and behavior is not None:
                behavior_text = (
                    str(behavior.get("text") or "")
                    .replace("{npc}", npc_name)
                    .replace("{trust}", trust_label(after))
                )
                self.repo.append_event(
                    session,
                    room,
                    "npc.behavior",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "npc_id": npc_id,
                        "behavior_id": behavior.get("id"),
                        "trust": after,
                        "text": behavior_text,
                    },
                )
                if behavior_text:
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "table",
                        "table",
                        "system",
                        None,
                        {"text": behavior_text, "npc_behavior": npc_id},
                    )
            state["npc_behavior"] = behavior_map
        if changed:
            state["npc_trust"] = trust_map
            state["npc_trust_last"] = last_map
            self._save_scope_state(session, room, "main", state)
        return fired

    def _process_hook_followups(
        self,
        session: Session,
        room: Room,
        member,
        actor_character,
        state: dict[str, Any],
        *,
        scene_id: str,
        visibility: str,
        turn_id: str,
    ) -> list[dict[str, Any]]:
        """结算到期的延迟钩子后果，只处理当前行动者自己的钩子。

        钩子属于角色，不属于房间；多人同房时不能让 A 的延迟后果
        扣到 B 的 SAN。其他玩家的待触发项继续保留，等他们自己行动。
        """
        pending = [
            item for item in (state.get("hook_pending") or []) if isinstance(item, dict)
        ]
        if not pending:
            return []
        current_turn = int(state.get("turn_count", 0) or 0)
        raw_world = (
            state.get("world_clock_min")
            if state.get("world_clock_min") is not None
            else (room.state_json or {}).get("world_clock_min", 0)
        )
        # 部分规则/房间（如自定义 d100）只推进 clock_min 或未启用后台
        # 世界时钟；延迟钩子以两者中较新的时间作为有效时钟，避免永不到期。
        world_clock = max(
            int(raw_world or 0), int(state.get("clock_min", 0) or 0)
        )
        due: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for item in pending:
            owner_profile = item.get("profile_id")
            owner_member = item.get("member_id")
            owned_by_actor = (
                owner_profile is not None
                and member.profile_id is not None
                and int(owner_profile) == int(member.profile_id)
            ) or (
                owner_profile is None
                and owner_member is not None
                and int(owner_member) == int(member.id)
            )
            if not owned_by_actor:
                keep.append(item)
                continue
            due_world = item.get("due_world_clock_min")
            if due_world is not None:
                if world_clock < int(due_world):
                    keep.append(item)
                    continue
            elif current_turn < int(item.get("due_turn", 0) or 0):
                keep.append(item)
                continue
            due.append(item)
        if not due:
            return []

        ruleset, pack = self._resolve_room_ruleset(session, room)
        ctx = self._tool_context(
            session,
            room,
            member,
            ruleset,
            pack,
            room_character=actor_character,
            action="",
            turn_id=turn_id,
            visibility=visibility,
            state_override=state,
            scene_id=scene_id,
        )
        fired: list[dict[str, Any]] = []
        fired_ids = {str(item) for item in (state.get("hook_followups_fired") or [])}
        for item in due:
            event_id = str(item.get("event_id") or "")
            text = str(item.get("text") or "").replace(
                "{value}", str(item.get("value") or "")
            )
            consequences = self.tools._apply_hook_consequences(
                ctx, item.get("consequences") or {}, state
            )
            followup_flags = set(state.get("flags") or [])
            for flag in item.get("flags") or []:
                followup_flags.add(str(flag))
            state["flags"] = sorted(followup_flags)
            hook_status = dict(state.get("hook_status") or {})
            if event_id:
                hook_status[event_id] = "escalated"
            state["hook_status"] = hook_status
            fired_ids.add(str(item.get("id") or event_id))
            payload = {
                "id": item.get("id"),
                "event_id": event_id,
                "field": item.get("field"),
                "value": item.get("value"),
                "text": text,
                "consequences": consequences,
                "due_turn": item.get("due_turn"),
                "due_world_clock_min": item.get("due_world_clock_min"),
            }
            self.repo.append_event(
                session,
                room,
                "character.hook.followup",
                "dm",
                "dm",
                "system",
                None,
                payload,
            )
            if text:
                # 玩家可见的钩子后果；对局主持 Agent 会把它当作最近一条
                # 系统消息，在下一段叙事里自然承接。
                self.repo.append_event(
                    session,
                    room,
                    "system.message",
                    "table",
                    visibility,
                    "system",
                    None,
                    {"text": text, "hook_followup": True},
                )
            fired.append(payload)

        state["hook_pending"] = keep
        state["hook_followups_fired"] = sorted(fired_ids)
        self._save_scope_state(session, room, scene_id, state)
        return fired

    def _save_scope_state(
        self,
        session: Session,
        room: Room,
        scene_id: str,
        state: dict[str, Any],
    ) -> None:
        if not scene_id or scene_id == "main":
            # 后台 world clock 可能在行动期间推进：保存时取最新值与最大值，
            # 保证世界时钟单调连续、不会被旧快照回退或置空。
            latest_room = session.scalar(
                select(Room).where(Room.id == room.id).with_for_update()
            )
            if latest_room is not None:
                latest_state = dict(latest_room.state_json or {})
                clock_values = [
                    int(value)
                    for value in (
                        state.get("world_clock_min"),
                        latest_state.get("world_clock_min"),
                    )
                    if value is not None
                ]
                state["world_clock_min"] = max(clock_values) if clock_values else 0
                if latest_state.get("world_clock_last_tick_at") is not None:
                    state["world_clock_last_tick_at"] = latest_state.get(
                        "world_clock_last_tick_at"
                    )
                fired = sorted(
                    {
                        *(latest_state.get("world_events_fired") or []),
                        *(state.get("world_events_fired") or []),
                    }
                )
                if fired:
                    state["world_events_fired"] = fired
            else:
                state["world_clock_min"] = int(state.get("world_clock_min") or 0)
            self.repo.update_state(session, room, state)
            return
        shared = dict(room.state_json or {})
        scenes = dict(shared.get("scene_states") or {})
        scene = dict(scenes.get(scene_id) or {})
        scene["state"] = state
        scenes[scene_id] = scene
        shared["scene_states"] = scenes
        self.repo.update_state(session, room, shared)

    def _select_action_member(
        self,
        session: Session,
        room: Room,
        profile_id: int | None,
        member_id: int | None = None,
    ) -> Any:
        return self.turn_orchestrator.select_action_member(
            session, room, profile_id, member_id
        )

    def _record_turn_violation(
        self,
        session_id: int,
        *,
        kind: str,
        profile_id: int | None,
        member_id: int | None,
        expected_member_id: int | None,
        turn_id: str,
        visibility: str = "table",
    ) -> None:
        """记录轮转违规采样事件；审计失败不改变原来的拒绝错误。"""
        try:
            with db_session() as session:
                room = self._require_room(session, int(session_id))
                self.repo.append_event(
                    session,
                    room,
                    "turn.violation",
                    "dm",
                    "dm",
                    "system",
                    profile_id,
                    {
                        "kind": kind,
                        "member_id": member_id,
                        "expected_member_id": expected_member_id,
                        "turn_id": turn_id,
                        "visibility": visibility,
                    },
                    canon=False,
                )
        except Exception:
            return

    def _select_member(
        self, session: Session, room: Room, profile_id: int | None
    ) -> Any:
        return self.turn_orchestrator.select_member(session, room, profile_id)

    def _member_character(self, session: Session, room: Room, member) -> Any:
        return self.turn_orchestrator.member_character(session, room, member)

    def _generated_story_request(
        self, session: Session, room: Room, players: list[RoomMember]
    ) -> dict[str, Any]:
        """组装正式生成故事所需的角色/房间请求与确定性签名（供预生成复用）。"""
        state = dict(room.state_json or {})
        run_sheet = room.run_sheet_json or {}
        ruleset_info = run_sheet.get("ruleset") or {}
        ruleset_id = ruleset_info.get("id") or room.ruleset_id
        ruleset_version = ruleset_info.get("version") or room.ruleset_version or "1.0"
        schema_version = (
            ruleset_info.get("character_schema_version")
            or room.character_schema_version
            or "1.0"
        )
        party_sheets: list[dict[str, Any]] = []
        play_mode = room_play_mode(room)
        from app.domain.play_mode import character_for_llm

        for member in players:
            room_character = self._member_character(session, room, member)
            sheet = active_sheet(room_character)
            if not isinstance(sheet, dict) or not sheet:
                continue
            visible_sheet = character_for_llm(
                sheet,
                play_mode=play_mode,
                story_injection=str(
                    getattr(room_character, "story_injection", "")
                    or "story_agent"
                ),
            )
            member_sheet = dict(visible_sheet)
            member_sheet["_profile_id"] = member.profile_id
            member_sheet["_member_id"] = member.id
            party_sheets.append(member_sheet)
        primary_character = party_sheets[0] if party_sheets else None
        if play_mode == "investigation":
            # 调查模式：正式故事生成同样剥离玩家角色及其背景/钩子。
            party_sheets = []
            primary_character = None
        previous_blueprint = (
            run_sheet.get("blueprint")
            if isinstance(run_sheet.get("blueprint"), dict)
            else {}
        )
        blueprint_version = (
            int(previous_blueprint.get("blueprint_version") or 1) + 1
            if previous_blueprint
            else 1
        )
        duration_min = int(room.time_target_min or 30)
        user_choice = state.get("story_pipeline_llm")
        user_choice = user_choice if isinstance(user_choice, bool) else None
        use_layered_llm = should_use_layered_story(
            duration_min, user_choice=user_choice
        )
        generate_kwargs = {
            "ruleset_id": ruleset_id,
            "ruleset_version": ruleset_version,
            "character_schema_version": schema_version,
            "tags": list(state.get("tags") or run_sheet.get("tags") or []),
            "difficulty": room.difficulty,
            "duration_min": duration_min,
            "title": run_sheet.get("title"),
            # 开始游戏会重生成正式故事；必须再次带上玩家冒险设想，
            # 否则 draft 阶段的文字会在 final 阶段丢失。
            "adventure": str(state.get("adventure_prompt") or ""),
            "character": primary_character,
            "party": party_sheets,
            "story_brief": state.get("story_brief") or {},
            "play_mode": play_mode,
        }
        signature_payload = {
            "ruleset_id": ruleset_id,
            "ruleset_version": ruleset_version,
            "schema_version": schema_version,
            "tags": generate_kwargs["tags"],
            "difficulty": room.difficulty,
            "duration_min": duration_min,
            "adventure": generate_kwargs["adventure"],
            "story_brief": generate_kwargs["story_brief"],
            "character": primary_character,
            "party": party_sheets,
            "blueprint_version": blueprint_version,
            "play_mode": play_mode,
        }
        return {
            "state": state,
            "party_sheets": party_sheets,
            "primary_character": primary_character,
            "blueprint_version": blueprint_version,
            "generate_kwargs": generate_kwargs,
            "use_layered_llm": use_layered_llm,
            "signature": request_signature(signature_payload),
        }

    def maybe_prefetch_generated_story(self, session_id: int) -> dict[str, Any]:
        """准备阶段后台预生成正式故事；开局按签名等待或复用结果。"""
        if not bool(settings.story_prefetch_enabled):
            return {"scheduled": False, "reason": "disabled"}
        with db_session() as session:
            room = self._require_room(session, int(session_id))
            state = dict(room.state_json or {})
            if room.status != "lobby" or state.get("story_stage") != "draft":
                return {"scheduled": False, "reason": "not_draft_lobby"}
            members = self.repo.list_members(session, room.id)
            players = (
                [member for member in members if member.role != "gm"]
                if room.dm_mode
                else members
            )
            if len(players) < room.min_players or any(
                not member.ready for member in players
            ):
                return {"scheduled": False, "reason": "not_ready"}
            if room.dm_mode:
                for member in players:
                    room_character = session.scalar(
                        select(RoomCharacter).where(
                            RoomCharacter.room_id == room.id,
                            RoomCharacter.member_id == member.id,
                        )
                    )
                    if (
                        room_character is None
                        or room_character.approval_status != "approved"
                    ):
                        return {"scheduled": False, "reason": "approval_pending"}
            request = self._generated_story_request(session, room, players)
            if not request["use_layered_llm"]:
                return {"scheduled": False, "reason": "policy_deterministic"}
            generate_kwargs = copy.deepcopy(request["generate_kwargs"])
            blueprint_version = int(request["blueprint_version"])
            signature = str(request["signature"])
            room_id = room.id

        return StoryPrefetchService.schedule(
            room_id,
            signature,
            generate_kwargs=generate_kwargs,
            blueprint_version=blueprint_version,
        )

    def _prepare_generated_story(
        self, session: Session, room: Room, players: list[RoomMember]
    ) -> dict[str, Any] | None:
        """短事务内组装正式故事生成请求；不调用 LLM。"""
        state = dict(room.state_json or {})
        if state.get("story_stage") != "draft":
            return None
        request = self._generated_story_request(session, room, players)
        state = copy.deepcopy(request["state"])
        generate_kwargs = copy.deepcopy(request["generate_kwargs"])
        blueprint_version = int(request["blueprint_version"])
        use_layered_llm = bool(request["use_layered_llm"])
        from app.application.quality_experiment_service import (
            assignment_for_room,
        )

        quality_experiment = assignment_for_room(room.id, state)
        if quality_experiment.get("enabled") and use_layered_llm:
            generate_kwargs["quality_experiment"] = quality_experiment
        return {
            "room_id": room.id,
            "state": state,
            "generate_kwargs": generate_kwargs,
            "blueprint_version": blueprint_version,
            "use_layered_llm": use_layered_llm,
            "signature": str(request["signature"]),
            "quality_experiment": quality_experiment,
        }

    def _generate_formal_story(self, prep: dict[str, Any]) -> dict[str, Any]:
        """事务外执行正式故事生成或等待预生成结果，不持有数据库事务/行锁。"""
        room_id = int(prep["room_id"])
        use_layered_llm = bool(prep["use_layered_llm"])
        generate_kwargs = copy.deepcopy(prep["generate_kwargs"])
        blueprint_version = int(prep["blueprint_version"])
        prefetch_hit = False
        prefetch_status = "disabled"
        if use_layered_llm:
            prefetched = None
            if bool(settings.story_prefetch_enabled):
                prefetched = StoryPrefetchService.wait(
                    room_id, str(prep["signature"])
                )
                if prefetched is not None:
                    prefetch_hit = True
                    prefetch_status = "hit"
                else:
                    current_status = StoryPrefetchService.status(room_id).get(
                        "status"
                    )
                    prefetch_status = (
                        str(current_status)
                        if current_status in {"failed", "none"}
                        else "miss"
                    )
            if prefetched is not None:
                story_data = prefetched
            else:
                story_data = self.story_generator.generate_layered_story(
                    instantiate=True,
                    blueprint_version=blueprint_version,
                    force_layered=True,
                    **generate_kwargs,
                )
        else:
            generated = self.story_generator.generate(**generate_kwargs)
            story_data = self.story_service.instantiate(generated)
            story_data["blueprint"] = StoryPipelineService().run(
                run_sheet=story_data,
                source="generated",
                status="approved",
                version=blueprint_version,
            )
        return {
            "story_data": story_data,
            "prefetch_hit": prefetch_hit,
            "prefetch_status": prefetch_status,
        }

    def _apply_generated_story(
        self,
        session: Session,
        room: Room,
        prep: dict[str, Any],
        generated: dict[str, Any],
    ) -> None:
        """在行锁保护的最新房间状态上应用正式故事；只保留受控字段。"""
        story_data = generated["story_data"]
        prefetch_hit = bool(generated.get("prefetch_hit"))
        prefetch_status = str(generated.get("prefetch_status") or "disabled")
        blueprint_version = int(prep["blueprint_version"])
        quality_experiment = prep.get("quality_experiment") or {}
        state = dict(room.state_json or {})
        ruleset, _pack = self._resolve_room_ruleset(session, room)
        new_state = ruleset.initial_state(story_data)
        for key in (
            "tags",
            "story_source",
            "gm_mode",
            "published",
            "target_visibility",
            "story_brief",
            "adventure_prompt",
            "play_mode",
            "kp_story_injection",
            "prep_characters",
            "preset_character_pool",
            "character_agent_sessions",
            "title_source",
            "title_status",
            "title_fallback",
            "title_error",
            "title_generated_at",
            "title_agent_model",
            "settings",
        ):
            if key in state:
                new_state[key] = copy.deepcopy(state[key])
        # 标题 Agent 可能已在故事生成期间完成；保留其标题与状态，不被故事稿覆盖。
        if (
            str(state.get("title_source") or "")
            in {"title_agent", "title_agent_fallback"}
            and str(state.get("title_status") or "") not in {"", "pending"}
            and str(room.title or "").strip()
        ):
            story_data["title"] = str(room.title)
        new_state["story_stage"] = "final"
        new_state["story_instance_id"] = story_data["instance"]["id"]
        if quality_experiment.get("enabled"):
            new_state["quality_experiment"] = quality_experiment
        # 保留房间已初始化/后台已推进的世界时钟，避免 finalize 把时钟重置为 0。
        new_state["world_clock_min"] = int(state.get("world_clock_min", 0) or 0)
        if state.get("world_clock_last_tick_at") is not None:
            new_state["world_clock_last_tick_at"] = state.get(
                "world_clock_last_tick_at"
            )
        room.module_id = story_data.get("id") or room.module_id
        # 异步标题 Agent 负责的标题不被故事稿覆盖；其余标题沿用原逻辑。
        if state.get("title_source") not in {
            "title_agent",
            "title_agent_fallback",
        }:
            room.title = story_data.get("title") or room.title
        narrative_quality = self._narrative_quality_preflight(
            room, story_data, title=room.title
        )
        if narrative_quality is not None:
            overall = narrative_quality.get("overall") or {}
            new_state["narrative_quality_gate"] = {
                "rubric_version": narrative_quality.get("rubric_version") or "",
                "score": overall.get("score"),
                "passed": overall.get("passed"),
                "hard_gate_failed": list(overall.get("hard_gate_failed") or []),
                "warning_codes": [
                    str(item.get("code") or "")
                    for item in (narrative_quality.get("findings") or [])
                    if isinstance(item, dict)
                    and item.get("severity") == "warning"
                ][:20],
                "generated_at": narrative_quality.get("generated_at") or "",
            }
        story_source = str(
            getattr(room, "story_source", None)
            or state.get("story_source")
            or "preset"
        )
        from app.domain.story_chain import story_chain_enabled

        if story_chain_enabled({**new_state, "story_source": story_source}):
            from app.domain.story_chain import (
                ROOT_CHAIN_ID,
                register_baseline_chain,
                update_chain,
            )

            narrative_gate = new_state.get("narrative_quality_gate") or {}
            generation_gate = story_data.get("generation_gate") or {}
            chain_quality = {
                "passed": bool(narrative_gate.get("passed", True))
                and bool(generation_gate.get("passed", True)),
                "narrative_quality_gate": narrative_gate,
                "generation_gate": generation_gate,
            }
            nodes = [
                item
                for item in (story_data.get("key_nodes") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            baseline_chain = register_baseline_chain(
                new_state,
                play_mode=room_play_mode(room),
                story_injection_policy="",
                story_instance_id=str(
                    (story_data.get("instance") or {}).get("id")
                    or new_state.get("story_instance_id")
                    or ""
                ),
                blueprint_version=int(blueprint_version or 1),
                title=room.title,
                premise=str(story_data.get("premise") or ""),
                summary=str(story_data.get("premise") or "")[:800],
                node_ids=[str(item.get("id")) for item in nodes],
                ending_ids=[
                    str(item.get("id"))
                    for item in (story_data.get("endings") or [])
                    if isinstance(item, dict) and item.get("id")
                ],
                quality_report=chain_quality,
            )
            update_chain(
                new_state,
                ROOT_CHAIN_ID,
                node_titles=[str(item.get("title") or "") for item in nodes],
            )
            try:
                from app.application.story_chain_eval_platform import (
                    _baseline_report,
                    record_evaluation,
                )

                record_evaluation(
                    session,
                    room_id=room.id,
                    chain_id=ROOT_CHAIN_ID,
                    report=_baseline_report(
                        baseline_chain,
                        room_play_mode(room),
                        experiment=quality_experiment,
                    ),
                    parent_chain_id="",
                    depth=0,
                    mode="baseline",
                    play_mode=room_play_mode(room),
                    role_visibility_policy=str(
                        baseline_chain.get("role_visibility_policy") or ""
                    ),
                    source="runtime",
                )
            except Exception:  # noqa: BLE001 - 中台入库失败不阻断开局
                pass
        self.repo.update_run_sheet(session, room, story_data)
        self.repo.update_state(session, room, new_state)
        scene = session.scalar(
            select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
        )
        if scene is not None:
            scene_json = story_data.get("scene") or {}
            scene.name = scene_json.get("name", scene.name)
            scene.map_mode = str(scene_json.get("map_mode", "zone"))
            scene.external_id = scene_json.get("id", scene.external_id)
            scene.scene_json = scene_json
            scene.version = int(scene.version or 1) + 1
        story_brief_state = (
            state.get("story_brief")
            if isinstance(state.get("story_brief"), dict)
            else {}
        )
        story_brief_applied = bool(
            str(story_brief_state.get("synopsis") or "").strip()
            or story_brief_state.get("notes")
        )
        self.repo.append_event(
            session,
            room,
            "story.finalized",
            "table",
            "table",
            "system",
            None,
            {
                "title": room.title,
                "nodes": len(story_data.get("key_nodes", [])),
                "story_brief_applied": story_brief_applied,
                "story_brief_edited": bool(state.get("story_brief_edited")),
                "prefetch_hit": prefetch_hit,
                "prefetch_status": prefetch_status,
                "narrative_quality": new_state.get("narrative_quality_gate") or {},
            },
        )

    def _finalize_generated_story(
        self, session: Session, room: Room, players: list[RoomMember]
    ) -> None:
        """兼容入口：在同一会话内完成生成与写入（开局路径已拆分为短事务）。"""
        prep = self._prepare_generated_story(session, room, players)
        if prep is None:
            return
        generated = self._generate_formal_story(prep)
        self._apply_generated_story(session, room, prep, generated)

    def _narrative_quality_preflight(
        self,
        room: Room,
        run_sheet: dict[str, Any],
        *,
        title: str | None = None,
    ) -> dict[str, Any] | None:
        """生成式故事的结构/叙事确定性 preflight；预设故事跳过。"""
        state = room.state_json if isinstance(room.state_json, dict) else {}
        story_source = str(
            getattr(room, "story_source", None)
            or state.get("story_source")
            or "preset"
        )
        if story_source == "preset" or not isinstance(run_sheet, dict):
            return None
        if not (run_sheet.get("clues") or run_sheet.get("gm_truth")):
            return None
        from app.application.narrative_eval_platform import evaluate_parsed_story
        from app.domain.narrative_quality_platform import (
            parse_story_markdown,
            render_story_sheet_markdown,
        )

        markdown = render_story_sheet_markdown(
            run_sheet,
            title=str(title or room.title or run_sheet.get("title") or ""),
            story_source=story_source,
        )
        return evaluate_parsed_story(
            parse_story_markdown(markdown), use_llm=False
        )

    def _party_warnings(
        self, session: Session, room: Room, members: list[RoomMember]
    ) -> list[str]:
        """队伍条件只做开局警告，不阻塞开局。"""
        requirements = (room.run_sheet_json or {}).get("character_requirements") or {}
        party = requirements.get("party") or []
        if not party:
            return []
        path = {
            "coc7e": "characteristics",
            "dnd5e_srd": "abilities",
        }.get(room.ruleset_id, "attributes")
        sheets = [
            active_sheet(self._member_character(session, room, member))
            for member in members
        ]
        warnings: list[str] = []
        for requirement in party:
            attribute = str(requirement.get("attribute") or "")
            try:
                minimum = int(requirement.get("min", 0))
                needed = int(requirement.get("at_least", 1))
            except (TypeError, ValueError):
                continue
            if not attribute:
                continue
            count = 0
            for sheet in sheets:
                values = sheet.get(path) or {}
                try:
                    if int(values.get(attribute, 0)) >= minimum:
                        count += 1
                except (TypeError, ValueError):
                    continue
            if count < needed:
                warnings.append(
                    f"队伍条件未满足：至少 {needed} 人 {attribute.upper()} "
                    f"≥ {minimum}（当前 {count} 人）"
                )
        return warnings

    @staticmethod
    def _public_character_projection(sheet: dict[str, Any]) -> dict[str, Any]:
        """AI 玩家可公开的展示信息：姓名/职业/头像/公开故事摘要；不含数值与暗线。"""
        background = sheet.get("background")
        if isinstance(background, dict):
            summary = str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        else:
            summary = str(background or "")
        if not summary.strip():
            summary = str(sheet.get("story") or "")
        return {
            "name": str(sheet.get("name") or "").strip(),
            "occupation": str(
                sheet.get("occupation") or sheet.get("class") or ""
            ).strip(),
            "avatar": sheet.get("avatar"),
            "theme_color": str(sheet.get("theme_color") or ""),
            "summary": " ".join(summary.split()).strip()[:240],
        }

    def _member_views(
        self, session: Session, room: Room, viewer_profile_id: int | None = None
    ) -> list[dict]:
        views: list[dict] = []
        room_state = room.state_json if isinstance(room.state_json, dict) else {}
        story_source = str(
            getattr(room, "story_source", None)
            or room_state.get("story_source")
            or "preset"
        )
        for member in self.repo.list_members(session, room.id):
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            ai_character = (
                self.repo.get_room_character_for_member(session, room.id, member.id)
                if member.is_ai
                else None
            )
            ai_sheet = (ai_character.state_json or {}) if ai_character else {}
            ai_name = str(ai_sheet.get("name") or "同伴")
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            character_name = (
                str((room_character.state_json or {}).get("name") or "")
                if room_character
                else ""
            )
            pending_character = (
                member.role != "gm"
                and is_character_incomplete(room_character)
            )
            # 仅 AI-KP 模式下对房主隐藏 AI 角色的完整卡；人类 KP 模式
            # 下 KP 需要审核并掌握所有角色信息，因此不做隐藏。
            hide_ai_content = bool(
                member.is_ai
                and story_source != "preset"
                and not bool(room.dm_mode)
                and (
                    viewer_profile_id is None
                    or viewer_profile_id == room.host_profile_id
                )
            )
            character_sheet = (
                dict(room_character.state_json or room_character.snapshot_json or {})
                if room_character
                else {}
            )
            character_preset = bool(
                member.is_ai
                and story_source == "preset"
                and str(character_sheet.get("_pregen_id") or "").strip()
            )
            character_regeneratable = bool(
                member.is_ai
                and room.status == "lobby"
                and not character_preset
            )
            character_occupation = ""
            character_summary = ""
            character_theme_color = str(
                character_sheet.get("theme_color") or ""
            )
            if hide_ai_content:
                # 可见信息（姓名/职业/头像/公开摘要）仍展示；只是完整角色卡、
                # 属性技能与暗线不对房主开放。
                public = self._public_character_projection(character_sheet)
                pending_character = (
                    member.role != "gm"
                    and is_character_incomplete(room_character)
                )
                display_name = (
                    public["name"]
                    or f"AI 同伴 {member.seat_no}"
                )
                avatar_url = public["avatar"]
                character_name = public["name"]
                character_avatar = public["avatar"]
                character_occupation = public["occupation"]
                character_summary = public["summary"]
            else:
                display_name = (
                    profile.display_name
                    if profile
                    else (ai_name if member.is_ai else "玩家")
                )
                avatar_url = (
                    profile.avatar_url
                    if profile
                    else (ai_sheet.get("avatar") if member.is_ai else None)
                )
                character_avatar = (
                    character_sheet.get("avatar")
                    if room_character
                    else None
                )
                if member.is_ai:
                    public = self._public_character_projection(character_sheet)
                    character_occupation = public["occupation"]
                    character_summary = public["summary"]
            views.append(
                {
                    "member_id": member.id,
                    "profile_id": member.profile_id,
                    "display_name": display_name,
                    "avatar_url": avatar_url,
                    "role": member.role,
                    "is_gm": member.role == "gm",
                    "seat_no": member.seat_no,
                    "ready": member.ready,
                    "is_ai": member.is_ai,
                    "status": member.status,
                    "character_name": character_name,
                    "character_avatar": character_avatar,
                    "character_occupation": character_occupation,
                    "character_summary": character_summary,
                    "character_theme_color": character_theme_color,
                    "character_hidden": hide_ai_content,
                    "approval_status": (
                        room_character.approval_status if room_character else None
                    ),
                    "story_injection": (
                        room_character.story_injection if room_character else None
                    ),
                    "pending_character": pending_character,
                    "pending_character_label": (
                        PENDING_CHARACTER_LABEL if pending_character else ""
                    ),
                    "character_preset": character_preset,
                    "character_regeneratable": character_regeneratable,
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

    def _expire_madness(
        self, session: Session, room: Room
    ) -> list[dict[str, Any]]:
        """按当前世界时钟结算到期短暂疯狂并持久化状态。"""
        state = dict(room.state_json or {})
        events = self.madness.expire_for_room(session, room, state)
        if state != (room.state_json or {}):
            self.repo.update_state(session, room, state)
        return events

    def _build_view(
        self,
        session: Session,
        room: Room,
        profile_id: int | None = None,
    ) -> SessionView:
        self._expire_madness(session, room)
        ruleset, pack = self._resolve_room_ruleset(session, room)
        members = self._member_views(session, room, profile_id)
        member = self._select_member(session, room, profile_id) if members else None
        room_character = None
        if member is not None and member.role != "gm":
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
        sheet = active_sheet(room_character) if room_character else {}
        state = dict(room.state_json or {})
        # 待发送提示与去重记录只留在服务端，不提前暴露给前端。
        state.pop("pending_hint", None)
        state.pop("character_agent_sessions", None)
        state.pop("node_attempts", None)
        state.pop("guide_attempts", None)
        state.pop("guide_last", None)
        state.pop("guide_alerted", None)
        state.pop("terminal_wait_state", None)
        state.pop("replan_log", None)
        state.pop("replan_count", None)
        from app.domain.story_chain import story_chain_policy as _chain_policy

        _policy = _chain_policy(
            {**state, "story_source": state.get("story_source") or getattr(room, "story_source", "")}
        )
        resolved_chain_enabled = bool(_policy["story_chain_enabled"])
        # 动态分支/新走向：前端只拿精简视图（隐藏原线归档细节与未发现事实全文）。
        if isinstance(state.get("dynamic_branch"), dict):
            from app.domain.dynamic_branch import branch_view_payload

            state["dynamic_branch"] = branch_view_payload(state)
        if isinstance(state.get("story_chains"), dict):
            from app.domain.story_chain import chain_view_payload

            state["story_chains"] = chain_view_payload(state)
        # 玩法模式与筹备候选角色：旧房间缺省按饰演；候选角色按查看者投影，
        # 未授权的暗线与完整角色卡不下发到前端（含 WebSocket 推送视图）。
        state["play_mode"] = room_play_mode(room)
        state["story_chain_enabled"] = resolved_chain_enabled
        state["story_chain_allowed"] = bool(_policy["story_chain_allowed"])
        state["story_chain_can_enable"] = bool(_policy["story_chain_can_enable"])
        state["story_chain_disabled_code"] = str(
            _policy["story_chain_disabled_code"] or ""
        )
        state["story_chain_disabled_reason"] = str(
            _policy["story_chain_disabled_reason"] or ""
        )
        state["roleplay_experiment_enabled"] = bool(
            _policy["roleplay_experiment_enabled"]
        )
        state["roleplay_experiment_warning"] = str(
            _policy["roleplay_experiment_warning"] or ""
        )
        state["temporary_branch_enabled"] = bool(
            _policy["temporary_branch_enabled"]
        )
        state["temporary_branch_allowed"] = bool(
            _policy["temporary_branch_allowed"]
        )
        state["temporary_branch_disabled_reason"] = str(
            _policy["temporary_branch_disabled_reason"] or ""
        )
        if isinstance(state.get("quality_experiment"), dict):
            _experiment_view = state["quality_experiment"]
            state["quality_experiment"] = {
                key: _experiment_view.get(key)
                for key in ("experiment_id", "variant", "enabled")
                if key in _experiment_view
            }
        from app.domain.preset_pool import build_preset_pool, public_preset_pool

        raw_preset_pool = state.get("preset_character_pool")
        if not isinstance(raw_preset_pool, list):
            raw_preset_pool = (
                build_preset_pool(
                    pack,
                    room.module_id,
                    str(
                        getattr(room, "story_source", None)
                        or state.get("story_source")
                        or "preset"
                    ),
                )
                if pack is not None
                else []
            )
        state["preset_character_pool"] = public_preset_pool(raw_preset_pool)
        from app.application.prep_character_service import PrepCharacterService

        state["prep_characters"] = PrepCharacterService.visible_for_viewer(
            session, self.repo, room, profile_id
        )
        run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
        ending_choices: list[dict[str, Any]] = []
        if room.status == "playing":
            current_node_id = str(state.get("current_node_id") or "")
            current_node = next(
                (
                    item
                    for item in (run_sheet.get("key_nodes") or [])
                    if str(item.get("id") or "") == current_node_id
                ),
                None,
            )
            branch_view_for_choices = (
                state.get("dynamic_branch")
                if isinstance(state.get("dynamic_branch"), dict)
                else {}
            )
            branch_active_view = (
                branch_view_for_choices.get("active")
                if isinstance(branch_view_for_choices.get("active"), dict)
                else None
            )
            on_new_direction_node = bool(
                branch_active_view
                and branch_active_view.get("mode") in {"fork", "ending"}
                and current_node_id
                in set(branch_active_view.get("node_ids") or [])
            )
            if (
                current_node is not None
                and not current_node.get("links")
                and not on_new_direction_node
            ):
                ending_choices = ending_choice_options(run_sheet, state)
        panel = ruleset.build_panel(sheet, state=state, viewer="player")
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
            "preset_tier": module_data.preset_tier if module_data else "",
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
            ending_choices=ending_choices,
            state_override=state,
        )


def refresh_room_content_views() -> int:
    """把内容包中只影响展示的字段回填到旧房间快照。

    目前只回填 NPC 头像：它不改变剧情和数值，旧房间也能在地图上看到 NPC。
    """
    loader = ContentPackLoader()
    updated = 0
    with db_session() as session:
        rooms = list(session.scalars(select(Room)).all())
        for room in rooms:
            if not room.content_pack_id or not room.module_id:
                continue
            try:
                pack = loader.get(room.content_pack_id, room.content_pack_version)
                module = pack.module(room.module_id)
            except Exception:
                continue
            module_npcs = {
                str(item.get("id")): item
                for item in (module.data or {}).get("npcs") or []
                if isinstance(item, dict) and item.get("id")
            }
            run_sheet = dict(room.run_sheet_json or {})
            changed = False
            npcs = []
            for npc in run_sheet.get("npcs") or []:
                if not isinstance(npc, dict):
                    npcs.append(npc)
                    continue
                source = module_npcs.get(str(npc.get("id")))
                if (
                    source
                    and source.get("avatar")
                    and npc.get("avatar") != source["avatar"]
                ):
                    npc = {**npc, "avatar": source["avatar"]}
                    changed = True
                npcs.append(npc)
            if changed:
                run_sheet["npcs"] = npcs
                GameRepository().update_run_sheet(session, room, run_sheet)
                updated += 1
    return updated
