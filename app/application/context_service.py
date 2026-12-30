import copy
import json
from dataclasses import replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.keeper_policy import (
    behavior_for_trust,
    keeper_contract,
    knowledge_for_trust,
    trust_label,
)
from app.application.mode_agent import agent_config_for_ruleset
from app.application.replan_service import is_recovery_node
from app.domain.dynamic_branch import branch_context_payload
from app.application.retrieval_service import RetrievalService
from app.domain.rag_log import redact_text as _rag_redact_text, sha256_text
from app.config import settings
from app.domain.coc_skills import social_profile
from app.domain.combat import combat_summary
from app.domain.content import ContentPack
from app.tools.policy import build_tool_catalog
from app.domain.item_visibility import public_item_visible
from app.domain.narration_pacing import scene_pressure_for
from app.domain.narrative_keyframe import enrich_scene_keyframe
from app.domain.play_mode import character_visibility_policy, room_play_mode
from app.domain.narrative_signals import evaluate_narrative_signals
from app.domain.story_foreshadow import foreshadow_context_summary
from app.domain.story_ledgers import build_story_ledgers
from app.domain.rulesets.base import RuleSet
from app.domain.session_overlay import effective_run_sheet, overlay_counts
from app.domain.story_chain import chain_context_payload, story_chain_enabled
from app.domain.story_graph import available_ending_choices
from app.domain.room_state import should_skip_story_prep
from app.domain.story_package import build_story_package, host_story_package_view
from app.domain.tags import tag_labels
from app.domain.views import MessageView
from app.infrastructure.db.models import Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.rulesets.custom_d100.common import active_sheet
from app.rulesets.custom_d100.v1 import CustomD100V1


def _fact_bigrams(text: str) -> set[str]:
    """中文事实的粗粒度相似度：只保留字母/数字/汉字，按二元组切分。"""
    chars = [char for char in str(text or "").lower() if char.isalnum()]
    if len(chars) < 2:
        return {str(text or "")} if text else set()
    return {"".join(chars[index : index + 2]) for index in range(len(chars) - 1)}


def _fact_available(fact: str, evidence: str) -> bool:
    """事实是否已在上下文中可读；允许模型上下文里的同义复述。"""
    if not fact:
        return True
    if fact in evidence:
        return True
    fact_grams = _fact_bigrams(fact)
    if len(fact_grams) < 3:
        return False
    evidence_grams = _fact_bigrams(evidence)
    overlap = len(fact_grams & evidence_grams)
    return overlap / len(fact_grams) >= 0.6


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
        recent_full_messages: int | None = None,
        digest_chars: int | None = None,
    ) -> None:
        self.repo = repo
        self.recent_limit = recent_limit or settings.context_recent_messages
        self.char_budget = char_budget or settings.context_message_budget
        self.recent_full_messages = (
            recent_full_messages or settings.context_recent_full_messages
        )
        self.digest_chars = digest_chars or settings.context_digest_chars
        self.retrieval_service = retrieval_service or RetrievalService(repo)

    # 背景/暗线注入关闭或仅提交 KP 时，对局主持 Agent 只能看到机械/外观信息。
    STORY_PRIVATE_CHARACTER_FIELDS = (
        "background",
        "secret_line",
        "story",
        "solo_hook",
        "key_connections",
        "important_person",
        "meaningful_place",
        "precious_item",
    )

    @classmethod
    def character_for_story_context(
        cls,
        room_character: RoomCharacter | None,
        sheet: dict[str, Any],
        *,
        play_mode: str = "roleplay",
    ) -> dict[str, Any]:
        """按玩法模式与 story_injection 统一投影；不可见时全程不进入 LLM 上下文。"""
        from app.domain.play_mode import character_for_llm

        mode = str(
            getattr(room_character, "story_injection", "") or "story_agent"
        ).strip()
        return character_for_llm(
            sheet, play_mode=play_mode, story_injection=mode
        )

    def build(
        self,
        session: Session,
        room: Room,
        mode: str,
        action: str,
        *,
        ruleset: RuleSet | None = None,
        pack: ContentPack | None = None,
        phase: str = "",
        actor_character: Any = None,
        viewer_profile_id: int | None = None,
        state_override: dict[str, Any] | None = None,
        visibility: str = "table",
        turn_id: str = "",
        trace_id: str = "",
    ) -> dict[str, Any]:
        ruleset = ruleset or CustomD100V1()
        if not trace_id:
            from app.domain.trace import current_trace_id

            trace_id = current_trace_id()
        # 只注入当前行动玩家自己的 GM 密语频道；其他玩家的密语不进入本回合上下文。
        all_messages = self.repo.list_messages(
            session,
            room.id,
            profile_id=viewer_profile_id,
            include_player_gm=False,
            include_chat=False,
        )
        recent = all_messages[-self.recent_limit :]
        # 生成前秘密预检：暗线原文不得进入本回合 prompt（消息与检索证据都脱敏）。
        private_terms = self._private_terms(session, room)
        from app.application.story_memory_service import collect_privacy_terms

        _summary_private, hidden_terms = collect_privacy_terms(session, room)
        recent, messages_redacted = self._redact_messages(recent, private_terms)
        hierarchical_enabled = bool(settings.story_memory_hierarchical_enabled)
        if hierarchical_enabled:
            turn_limit = max(1, int(settings.memory_turn_layer_messages or 4))
            messages, message_meta = self._fit_messages(
                recent, include_digest=False, full_limit=turn_limit
            )
        else:
            messages, message_meta = self._fit_messages(recent)

        if actor_character is not None:
            room_character = actor_character
        elif viewer_profile_id is not None:
            # 按查看者解析自己的角色卡，避免未显式传 actor 时误用房间第一张卡。
            viewer_member = self.repo.get_member_by_profile(
                session, room.id, viewer_profile_id
            )
            room_character = (
                self.repo.get_room_character_for_member(
                    session, room.id, viewer_member.id
                )
                if viewer_member is not None
                else None
            ) or self.repo.get_room_character(session, room.id)
        else:
            room_character = self.repo.get_room_character(session, room.id)
        scene = self.repo.get_scene(session, room.id)
        summaries = self.repo.list_memory_summaries(session, room.id, limit=4)
        highlights = self.repo.list_memory_highlights(
            session, room.id, limit=settings.memory_highlight_limit
        )
        # 分源配额：摘要与亮点各自限额，超出的旧条目先丢弃。
        summaries, summary_meta = self._trim_memory(
            summaries, settings.memory_summary_context_budget
        )
        highlights, highlight_meta = self._trim_memory(
            highlights, settings.memory_highlight_context_budget
        )
        decisions = self.repo.list_decisions(session, room.id, limit=5)
        # 单独行动使用玩家自己的场景状态（当前节点/线索/位置），
        # 不读取队伍共享节点，避免分头行动时看到别人推进后的场景。
        state = dict(
            state_override if state_override is not None else (room.state_json or {})
        )
        # NPC 信任在下面会被从 LLM 可见 state 中移除，但生成 NPC 视图仍需要它。
        npc_trust = state.get("npc_trust") or {}
        overlay_state = dict(state)
        # 内部计时/去重数据不进入 LLM 上下文。
        for internal_key in (
            "pending_hint",
            "node_attempts",
            "secret_threads",
            "last_progress_at",
            "turns_since_progress",
            "last_hint_at",
            "party_warnings",
            "failure_pressure",
            "recovery_scars",
            "replan_count",
            "action_options",
            "replan_log",
            "pending_dynamic_node",
            "dynamic_branch",
            "story_chains",
            "session_overlay",
            "npc_trust",
            "preset_character_pool",
            "prep_synopsis_sent",
            "character_agent_sessions",
            "hook_meta",
            "hook_pending",
            "hook_status",
            "hook_resolutions",
            "hook_events_fired",
            "hook_followups_fired",
        ):
            state.pop(internal_key, None)
        secret_context = self.repo.list_resolved_secret_threads(
            session, room.id, viewer_profile_id
        )
        base_run_sheet = room.run_sheet_json or {}
        # 生成期 run_sheet 保持只读；运行期 dynamic/recovery/兜底结局从 session overlay 合并。
        run_sheet = effective_run_sheet(base_run_sheet, overlay_state)
        skip_story_prep = should_skip_story_prep(
            state.get("story_source") or getattr(room, "story_source", None),
            bool(getattr(room, "dm_mode", False)),
        )
        story_brief_for_context = (
            {}
            if skip_story_prep
            else (
                state.get("story_brief")
                if isinstance(state.get("story_brief"), dict)
                else {}
            )
        )
        story_package = build_story_package(
            base_run_sheet,
            story_brief=story_brief_for_context,
            source=str(
                state.get("story_source")
                or base_run_sheet.get("source")
                or "preset"
            ),
            generation_meta={
                "prompt_version": settings.story_generation_prompt_version,
                "model": (
                    settings.story_generation_model
                    or settings.story_pipeline_model
                    or settings.story_draft_model
                    or settings.deepseek_model
                ),
            },
        )
        story_package_context = host_story_package_view(story_package)
        current_node = self._current_node(run_sheet, state)
        resolved = list(state.get("resolved_nodes", []))
        # recovery 是系统过渡节点，不进入“剩余剧情节拍”，避免模型把它当主线目标。
        plot_nodes = [
            node
            for node in run_sheet.get("key_nodes", [])
            if not is_recovery_node(node)
        ]
        all_node_ids = [node["id"] for node in plot_nodes]
        all_discovered_clues = [
            clue
            for clue in run_sheet.get("clues", [])
            if clue.get("id") in state.get("clues", [])
        ]
        # 世界书分源配额：线索太多时保留最近发现的部分。
        clue_limit = max(1, int(settings.world_clue_context_limit))
        discovered_clues = all_discovered_clues[-clue_limit:]
        world_clues_trimmed = max(0, len(all_discovered_clues) - len(discovered_clues))
        node_titles = {node.get("id"): node.get("title", "") for node in plot_nodes}
        objective = ""
        if current_node:
            guidance = current_node.get("guidance") or {}
            # 用剧情描述而不是规则提示做目标：后者（“需要侦查…”）进入
            # 每轮上下文时容易被模型当成必须复述的旁白。
            objective = (
                f"{current_node.get('title', '')}："
                f"{guidance.get('story') or guidance.get('standard') or ''}"
            ).strip("：")
        # 故事圣经：只放长局容易丢的主线骨架，不重复完整节点图。
        story_bible = {
            "premise": run_sheet.get("premise", ""),
            "current_objective": objective,
            "resolved_beats": [
                node_titles[node_id]
                for node_id in all_node_ids
                if node_id in resolved and node_titles.get(node_id)
            ],
            "remaining_beats": [
                node_titles[node_id]
                for node_id in all_node_ids
                if node_id not in resolved and node_titles.get(node_id)
            ],
            "key_flags": list(state.get("flags") or []),
        }
        # 模组作者写给 GM 的真相：只进入 GM 上下文，不向玩家展示。
        gm_truth = str(run_sheet.get("gm_truth") or "").strip()
        if gm_truth:
            story_bible["gm_truth"] = gm_truth
        # v4 故事深度结构：主题控制思想/戏剧问题/世界硬事实/主角档案摘要。
        if str(run_sheet.get("controlling_idea") or "").strip():
            story_bible["controlling_idea"] = str(run_sheet["controlling_idea"])
        if str(run_sheet.get("dramatic_question") or "").strip():
            story_bible["dramatic_question"] = str(run_sheet["dramatic_question"])
        world_facts = [
            str(item.get("text") or "").strip()
            for item in (run_sheet.get("world_facts") or [])
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]
        if world_facts:
            story_bible["world_facts"] = world_facts[:12]
        open_foreshadowing = foreshadow_context_summary(run_sheet, state)
        if open_foreshadowing:
            story_bible["open_foreshadowing"] = open_foreshadowing
        protagonist = run_sheet.get("protagonist_profile")
        if isinstance(protagonist, dict) and protagonist:
            story_bible["protagonist_profile"] = {
                key: protagonist.get(key)
                for key in (
                    "name",
                    "desire",
                    "fear",
                    "flaw",
                    "mask",
                    "suppressed_pressure",
                    "stakes",
                    "personal_cost",
                    "relationship_binding",
                )
                if protagonist.get(key) not in (None, "", [], {})
            }
        story_brief = {} if skip_story_prep else (state.get("story_brief") or {})
        if isinstance(story_brief, dict) and story_brief.get("synopsis"):
            story_bible["gm_agreed_synopsis"] = story_brief.get("synopsis", "")
            story_bible["gm_notes"] = list(story_brief.get("notes") or [])[-3:]

        # 检索层：正常行动检索相关过去事件；指代查询额外回看最近对话。
        # AI GM 可读全房间情节事件，但 DM 秘密不在这里展开（只给事件文本）。
        retrieval = self.retrieval_service.retrieve(
            session,
            room,
            action,
            scope="gm",
            exclude_seq=room.last_event_seq if mode == "action" else None,
            viewer_profile_id=viewer_profile_id,
        )
        # 先脱敏再去重：消息与检索证据使用同一份“……”文本，去重仍然有效。
        retrieval = self._redact_retrieval(retrieval, private_terms)
        # 检索结果与最近消息去重，避免同一段文本既进 messages 又进 retrieval。
        retrieval = self._dedupe_retrieval(retrieval, recent)
        # 14.8A 观测：结构化记录本次检索（脱敏/哈希/ID），失败不阻断上下文构建。
        rag_log_id: int | None = None
        if bool(settings.rag_log_enabled):
            try:
                from app.application.rag_log_service import record_rag_log

                rag_log_id = record_rag_log(
                    session,
                    room=room,
                    phase=phase or ("start" if mode == "start" else mode),
                    scope="gm",
                    query=action,
                    retrieval=retrieval,
                    private_terms=private_terms,
                    turn_id=turn_id,
                    trace_id=trace_id,
                    prompt_section="retrieval",
                    recent_messages=len(recent),
                )
                if rag_log_id is not None:
                    retrieval = {**retrieval, "log_id": rag_log_id}
            except Exception:  # noqa: BLE001 - 观测日志失败不影响默认检索/生成
                rag_log_id = None

        # 必需事实：规则层认为当前节点必须成立的事实；缺了就主动注入。
        required_facts = [
            str(item)
            for item in ((current_node or {}).get("required_facts") or [])
            if str(item).strip()
        ]
        # 事实可读性不只看最近消息/RAG：当前节点提示与已发现线索也在模型上下文里。
        node_evidence = [
            str((current_node or {}).get("summary") or ""),
            *[
                str(value)
                for value in ((current_node or {}).get("guidance") or {}).values()
            ],
            *[
                str(clue.get("text") or "")
                for clue in discovered_clues
                if isinstance(clue, dict)
            ],
        ]
        message_evidence = "\n".join(
            str(message.get("text") or "")
            for message in messages
            if isinstance(message, dict)
        )
        retrieval_evidence = "\n".join(
            str(item.get("text") or "")
            for item in retrieval.get("items") or []
            if isinstance(item, dict)
        )
        node_text = "\n".join(node_evidence)
        required_fact_items = []
        required_fact_sources = {"messages": 0, "retrieval": 0, "node": 0}
        for fact in required_facts:
            # 分源归因：哪个来源真正提供了这条必需事实。
            sources = [
                name
                for name, evidence in (
                    ("messages", message_evidence),
                    ("retrieval", retrieval_evidence),
                    ("node", node_text),
                )
                if _fact_available(fact, evidence)
            ]
            for name in sources:
                required_fact_sources[name] += 1
            required_fact_items.append(
                {"text": fact, "recalled": bool(sources), "sources": sources}
            )
        missing_required_facts = [
            item["text"] for item in required_fact_items if not item["recalled"]
        ]
        required_fact_recall = (
            round(
                (len(required_facts) - len(missing_required_facts))
                / len(required_facts),
                3,
            )
            if required_facts
            else 1.0
        )
        clue_source_visibility = self._clue_source_visibility(
            run_sheet,
            state,
            str((current_node or {}).get("id") or ""),
            discovered_clues,
        )

        hook_events_context = self._triggered_hooks_for_context(
            run_sheet,
            room_character,
            state,
            play_mode=room_play_mode(room),
        )
        quality_experiment_context = (
            overlay_state.get("quality_experiment")
            if isinstance(overlay_state.get("quality_experiment"), dict)
            else {}
        )
        branch_context = branch_context_payload(overlay_state)
        story_chain_context = chain_context_payload(overlay_state)
        story_chain_context["enabled"] = story_chain_enabled(
            {
                **overlay_state,
                "story_source": overlay_state.get("story_source")
                or getattr(room, "story_source", ""),
            }
        )
        world = {
            "title": room.title,
            "premise": run_sheet.get("premise", ""),
            "dynamic_branch": branch_context,
            "story_chain": story_chain_context,
            "quality_experiment": {
                "experiment_id": quality_experiment_context.get("experiment_id"),
                "variant": quality_experiment_context.get("variant"),
                "constraint": quality_experiment_context.get("constraint") or "",
            }
            if quality_experiment_context.get("enabled")
            else {},
            "opening": run_sheet.get("opening", ""),
            "difficulty": room.difficulty,
            "current_node": current_node,
            "resolved_node_ids": resolved,
            "unresolved_node_ids": [
                node_id for node_id in all_node_ids if node_id not in resolved
            ],
            "npcs": self._npcs_for_context(
                run_sheet,
                npc_trust,
                ruleset.descriptor.id,
                state.get("npc_positions"),
            ),
            # 只暴露已经触发过的角色钩子，避免提前泄露未来剧情；
            # 对局主持 Agent 需要 event_id 才能调用 hook_action 记录玩家选择。
            "hook_events": hook_events_context,
            "discovered_clues": discovered_clues,
            "known_conclusions": [
                {
                    "id": item.get("id"),
                    "text": item.get("text", ""),
                }
                for item in (run_sheet.get("conclusions") or [])
                if str(item.get("id")) in (state.get("conclusions") or {})
            ],
            # 当前行动者可见的道具：公共关键道具 + 自己的个人道具。
            # 只用于让叙事自然引用/使用，不暴露未发现的公共道具。
            "inventory": self._inventory_for_context(
                session, room, state, viewer_profile_id
            ),
            # 全队实际随身物品：物品归属以实时背包/角色卡为准，供 GM 核对。
            "party_inventory": self._party_inventory_for_context(session, room),
            "cold_archive": self.retrieval_service.retrieve_cold_archives(
                session, room, action, viewer_profile_id
            ),
        }

        hierarchical_memory: dict[str, Any] | None = None
        if hierarchical_enabled:
            from app.application.story_memory_service import StoryMemoryService

            hierarchical_memory = StoryMemoryService(
                self.repo
            ).build_hierarchical_memory(
                session,
                room,
                state=overlay_state,
                run_sheet=run_sheet,
                private_terms=private_terms,
                hidden_terms=hidden_terms,
                objective=objective,
                resolved_titles=list(story_bible.get("resolved_beats") or []),
                remaining_titles=list(story_bible.get("remaining_beats") or []),
                discovered_clues=all_discovered_clues,
                known_conclusions=list(world.get("known_conclusions") or []),
                open_foreshadowing=open_foreshadowing,
                relationships=list(world.get("npcs") or []),
                ending_ids=[
                    str(item.get("id") or "")
                    for item in (run_sheet.get("endings") or [])
                    if isinstance(item, dict) and item.get("id")
                ],
                world_facts=world_facts,
            )
            summaries = list(hierarchical_memory.get("summary_items") or [])
            summary_meta = {
                "chars": int(
                    (hierarchical_memory.get("meta") or {}).get("chars", {}).get("total")
                    or 0
                ),
                "trimmed": int(
                    ((hierarchical_memory.get("meta") or {}).get("trimmed") or {}).get("small", 0)
                )
                + int(
                    ((hierarchical_memory.get("meta") or {}).get("trimmed") or {}).get("big", 0)
                ),
                "hierarchical": True,
            }

        module_id = room.module_id or run_sheet.get("id")
        module_data = (
            pack.module(module_id)
            if pack is not None and module_id in pack.modules
            else None
        )
        module_info = {
            "id": module_id,
            "content_pack_id": room.content_pack_id,
            "content_pack_version": room.content_pack_version,
            "title": (
                module_data.title
                if module_data
                else (run_sheet.get("title") or room.title)
            ),
            # Mock 引擎按脚本工作；真实 LLM 不注入该字段，避免浪费 token。
            "mock_script": (
                (
                    module_data.mock_script
                    if module_data
                    else run_sheet.get("mock_script")
                )
                if settings.llm_provider == "mock"
                else None
            ),
            "story_tags": tag_labels(
                state["story_tags"] if "story_tags" in state else state.get("tags", [])
            ),
            "story_source": state.get("story_source", "preset"),
        }
        scene_json = scene.scene_json if scene else {}
        scene_pressure = scene_pressure_for(current_node, scene_json, state, phase)
        ruleset_info = {
            "id": ruleset.descriptor.id,
            "version": room.ruleset_version or ruleset.descriptor.version,
            "engine_key": ruleset.descriptor.engine_key,
            "name": ruleset.descriptor.name,
            "agent_background": agent_config_for_ruleset(
                ruleset.descriptor.id
            ).prompt_background,
            "character_schema_version": ruleset.descriptor.character_schema_version,
            "license": {
                "name": ruleset.descriptor.license_name,
                "url": ruleset.descriptor.license_url,
                "attribution": ruleset.descriptor.attribution,
            },
            "system_prompt": ruleset.prompt_fragment(
                module=module_info,
                scene=scene_json,
                state=state,
                mode=mode,
            ),
            # 叙事与开局都不调用工具，不需要完整工具目录。
            "tool_catalog": (
                build_tool_catalog(
                    ruleset.tool_specs(pack=pack), agent_id="host_agent"
                )
                if phase not in {"narrate", "start"}
                else []
            ),
        }

        slim_run_sheet = {
            "id": run_sheet.get("id"),
            "title": run_sheet.get("title"),
            "premise": run_sheet.get("premise"),
            "opening": run_sheet.get("opening"),
            "instance": run_sheet.get("instance"),
        }
        if settings.llm_provider == "mock":
            # Mock 引擎需要内置脚本；真实模型不注入。
            slim_run_sheet["mock_script"] = run_sheet.get("mock_script")
        party_context = (
            self._party_for_context(session, room) if phase == "plan" else []
        )
        character_context = self.character_for_story_context(
            room_character,
            active_sheet(room_character),
            play_mode=room_play_mode(room),
        )
        if ruleset.descriptor.id == "coc7e" and phase == "plan":
            # 只给规划阶段一个很小的社交摘要，帮助 Agent 按卡面选 approach；
            # 不重复完整 47 项技能表，叙事阶段也不需要。
            character_context = dict(character_context)
            character_context["social"] = social_profile(character_context)
        actors = self._party_inventory_for_context(session, room)
        worldbook_context = self._worldbook_for_context(
            run_sheet, state, action, current_node
        )
        ledgers = self._context_ledgers(
            session,
            room,
            run_sheet,
            state,
            node_ids=all_node_ids,
            resolved=resolved,
            discovered_clues=discovered_clues,
            hook_events=hook_events_context,
            actors=actors,
            npcs=world["npcs"],
            scene_json=scene_json,
            worldbook=worldbook_context,
        )
        keyframe = self._scene_keyframe(
            run_sheet=run_sheet,
            state=state,
            current_node=current_node,
            scene_json=scene_json,
            scene_pressure=scene_pressure,
            phase=phase,
            actor_cards=actors,
            npcs=world["npcs"],
            discovered_clues=discovered_clues,
            required_facts=required_facts,
            visibility=visibility,
        )
        narrative_signal_state = evaluate_narrative_signals(
            run_sheet.get("narrative_signals"),
            run_sheet,
            state,
            foreshadowing_summary=(ledgers.get("foreshadowing") or {}).get(
                "summary"
            )
            or {},
        )
        recent_check = self._recent_check(session, room, room_character)
        combat_state = state.get("combat")
        combat_context = combat_summary(
            combat_state if isinstance(combat_state, dict) else None
        )
        state.pop("combat", None)
        memory_payload: dict[str, Any] = {
            "summaries": summaries,
            "highlights": highlights,
            "decisions": decisions,
            "layers": {
                "working": {
                    "messages": len(messages),
                    "budget_chars": self.char_budget,
                },
                "structured_state": {"present": True},
                "summaries": {
                    "count": len(summaries),
                    "budget_chars": settings.memory_summary_context_budget,
                },
                "highlights": {
                    "count": len(highlights),
                    "budget_chars": settings.memory_highlight_context_budget,
                },
                "retrieval": {
                    "count": retrieval.get("count", 0),
                    "budget_chars": settings.retrieval_context_budget,
                },
            },
        }
        memory_hierarchy_meta: dict[str, Any] = {}
        if hierarchical_memory is not None:
            meta = hierarchical_memory.get("meta") or {}
            budget = meta.get("budgets") or {}
            chars = meta.get("chars") or {}
            treated = [
                item
                for item in (hierarchical_memory.get("small_stages") or [])
                if isinstance(item, dict)
            ]
            big_treated = [
                item
                for item in (hierarchical_memory.get("big_stages") or [])
                if isinstance(item, dict)
            ]
            global_layer = hierarchical_memory.get("global")
            memory_payload["layers"].update(
                {
                    "turn": {
                        "messages": int(message_meta.get("full_messages") or 0),
                        "budget_messages": int(
                            settings.memory_turn_layer_messages or 4
                        ),
                        "used_chars": int(message_meta.get("used_chars") or 0),
                        "budget_chars": self.char_budget,
                    },
                    "small_stage": {
                        "count": len(treated),
                        "chars": int(chars.get("small") or 0),
                        "budget_chars": int(budget.get("small") or 0),
                    },
                    "big_stage": {
                        "count": len(big_treated),
                        "chars": int(chars.get("big") or 0),
                        "budget_chars": int(budget.get("big") or 0),
                    },
                    "global": {
                        "present": isinstance(global_layer, dict),
                        "chars": int(chars.get("global") or 0),
                        "budget_chars": int(budget.get("global") or 0),
                    },
                }
            )
            hierarchy_view = dict(hierarchical_memory)
            hierarchy_view["turn"] = memory_payload["layers"]["turn"]
            memory_payload["hierarchical"] = hierarchy_view
            memory_hierarchy_meta = {
                "scope": meta.get("scope") or {},
                "budgets": budget,
                "chars": chars,
                "trimmed": meta.get("trimmed") or {},
                "sources": meta.get("sources") or {},
                "persisted": meta.get("persisted") or {},
                "turn": memory_payload["layers"]["turn"],
            }
        context_play_mode = room_play_mode(room)
        context_character_visibility = character_visibility_policy(
            context_play_mode,
            str(getattr(room_character, "story_injection", "") or "story_agent"),
        )
        return {
            "mode": mode,
            "phase": phase,
            "room_id": int(room.id),
            "play_mode": context_play_mode,
            "character_visibility": context_character_visibility,
            "action": action,
            "recent_check": recent_check,
            "combat": combat_context,
            "story_package": story_package_context,
            "session_overlay": overlay_counts(overlay_state),
            "title": room.title,
            "difficulty": room.difficulty,
            # 只保留 Mock/适配器所需字段，避免把完整 run_sheet 注入每次调用。
            "run_sheet": slim_run_sheet,
            "world": world,
            "dynamic_branch": branch_context,
            "story_bible": story_bible,
            "state": state,
            "secret": secret_context,
            "character": character_context,
            # 规划阶段给对局主持 Agent 全队角色卡，允许它让任意真人/AI 角色
            # 承担检定；叙事阶段不需要这份完整数值，避免 token 膨胀。
            "party": party_context,
            "scene": scene_json,
            "scene_pressure": scene_pressure,
            "messages": messages,
            # 规则与模组：给 LLM 的规则提示、工具目录与 Mock 脚本。
            "ruleset": ruleset_info,
            # CoC 才有守秘人契约；其他模式为 None，不改变提示。
            "keeper": keeper_contract(ruleset.descriptor.id),
            "module": module_info,
            # 检索层：给模型的过去事件证据，与最近对话、摘要互补。
            "retrieval": retrieval,
            "required_facts": required_fact_items,
            "memory": memory_payload,
            "knowledge_ledger": ledgers["knowledge"],
            "character_ledger": ledgers["characters"],
            "fact_ledger": ledgers["facts"],
            "world_ledger": ledgers["world"],
            "foreshadowing_ledger": ledgers["foreshadowing"],
            "narrative_signals": narrative_signal_state,
            "scene_keyframe": keyframe,
            "style_guide": (
                run_sheet.get("style_guide")
                if isinstance(run_sheet.get("style_guide"), dict)
                else {}
            ),
            "worldbook": worldbook_context,
            "context_meta": {
                **message_meta,
                "summary_count": len(summaries),
                "highlight_count": len(highlights),
                "summary_chars": summary_meta["chars"],
                "summary_trimmed": summary_meta["trimmed"],
                "highlight_chars": highlight_meta["chars"],
                "highlight_trimmed": highlight_meta["trimmed"],
                "world_clues_trimmed": world_clues_trimmed,
                "retrieved_count": retrieval["count"],
                "retrieval_is_reference": retrieval["is_reference"],
                "retrieval_top_k": retrieval.get("top_k", 0),
                "retrieval_sources": retrieval.get("sources") or {},
                "retrieval_redacted": int(retrieval.get("redacted") or 0),
                "rag_log_id": rag_log_id,
                "memory_hierarchical": bool(hierarchical_memory is not None),
                "memory_hierarchy": memory_hierarchy_meta,
                "private_terms_count": len(private_terms),
                "messages_redacted": messages_redacted,
                "required_facts_count": len(required_facts),
                "required_facts_recalled": len(required_facts)
                - len(missing_required_facts),
                "required_facts_missing": missing_required_facts,
                "required_fact_recall": required_fact_recall,
                "required_fact_sources": required_fact_sources,
                # 阶段 D：当前节点线索来源是否带可消费元数据并进入上下文。
                "clue_source_visibility": clue_source_visibility,
                "ruleset_id": ruleset_info["id"],
                "ruleset_version": ruleset_info["version"],
                "room_id": int(room.id),
                "play_mode": context_play_mode,
                "character_visibility": context_character_visibility,
            },
        }

    @staticmethod
    def _clue_source_visibility(
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        current_node_id: str,
        discovered_clues: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """线索来源可见性：当前节点/已发现线索有多少带明确来源说明。"""
        source_fields = (
            "source_group",
            "source_npc",
            "source_character",
            "requires_item",
            "source_note",
        )

        def has_source(clue: dict[str, Any]) -> bool:
            return any(str(clue.get(key) or "").strip() for key in source_fields)

        node_clues = [
            clue
            for clue in (run_sheet.get("clues") or [])
            if isinstance(clue, dict)
            and str(clue.get("node_id") or "") == current_node_id
        ]
        with_meta = [clue for clue in node_clues if has_source(clue)]
        discovered_meta = [clue for clue in discovered_clues if has_source(clue)]
        return {
            "current_node_clues": len(node_clues),
            "with_source_metadata": len(with_meta),
            "source_visible_in_context": len(with_meta),
            "source_visible_rate": (
                round(len(with_meta) / len(node_clues), 3) if node_clues else None
            ),
            "discovered_clues": len(discovered_clues),
            "discovered_with_source": len(discovered_meta),
            "discovered_source_rate": (
                round(len(discovered_meta) / len(discovered_clues), 3)
                if discovered_clues
                else None
            ),
            "fields": list(source_fields),
        }

    def _inventory_for_context(
        self,
        session: Session,
        room: Room,
        state: dict[str, Any],
        viewer_profile_id: int | None,
    ) -> list[dict[str, Any]]:
        """给 GM 的道具视图：只含当前行动者可发现的物品。"""
        items = self.repo.list_items(
            session,
            room.id,
            profile_id=viewer_profile_id,
            include_public=True,
        )
        visible: list[dict[str, Any]] = []
        for item in items:
            if item.container == "public" and not public_item_visible(
                state, item.node_id, viewer_profile_id, item.clue_id
            ):
                continue
            visible.append(
                {
                    "id": item.id,
                    "name": item.name,
                    "description": str(item.description or "")[:120],
                    "container": item.container,
                    "uses_remaining": item.uses_remaining,
                    "effects": list(item.effects_json or []),
                    "clue_id": item.clue_id,
                }
            )
        limit = max(1, int(settings.inventory_context_limit))
        return visible[-limit:]

    def _party_for_context(self, session: Session, room: Room) -> list[dict[str, Any]]:
        """全队角色卡摘要：让对局主持 Agent 知道每个真人/AI 角色的数值。

        完整技能表只进入规划阶段；工具执行时仍从数据库实时读取角色卡，
        因此这里列出的值只用于选择行动者与技能，不参与结算。
        """
        party: list[dict[str, Any]] = []
        for member in self.repo.list_members(session, room.id):
            if member.role == "gm":
                continue
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            party.append(
                {
                    "member_id": member.id,
                    "profile_id": member.profile_id,
                    "is_ai": bool(member.is_ai),
                    "name": str(sheet.get("name") or "角色"),
                    "occupation": str(sheet.get("occupation") or ""),
                    "attributes": dict(
                        sheet.get("characteristics") or sheet.get("attributes") or {}
                    ),
                    "skills": dict(sheet.get("skills") or {}),
                    "conditions": list(sheet.get("conditions") or []),
                    "inventory": list(sheet.get("inventory") or []),
                    "voice": (
                        dict(sheet.get("voice"))
                        if isinstance(sheet.get("voice"), dict)
                        else {}
                    ),
                }
            )
        return party

    def _worldbook_for_context(
        self,
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        action: str,
        current_node: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """按关键词/节点触发世界书条目；可见性条件来自状态，不满足不注入。"""
        entries = run_sheet.get("worldbook")
        if not isinstance(entries, list):
            return []
        text = str(action or "")
        node_id = str((current_node or {}).get("id") or "")
        clues = {str(item) for item in (state.get("clues") or [])}
        flags = {str(item) for item in (state.get("flags") or [])}
        matched: list[dict[str, Any]] = []
        limit = max(1, int(settings.worldbook_context_limit))
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("text"):
                continue
            node_ids = [str(item) for item in (entry.get("node_ids") or []) if str(item)]
            keywords = [str(item) for item in (entry.get("keywords") or []) if str(item)]
            triggered = (node_id and node_id in node_ids) or any(
                keyword in text for keyword in keywords
            )
            if not triggered:
                continue
            requires_clues = [
                str(item) for item in (entry.get("requires_clues") or []) if str(item)
            ]
            if any(item not in clues for item in requires_clues):
                continue
            requires_flags = [
                str(item) for item in (entry.get("requires_flags") or []) if str(item)
            ]
            if any(item not in flags for item in requires_flags):
                continue
            matched.append(
                {
                    "id": str(entry.get("id") or ""),
                    "text": str(entry.get("text") or ""),
                }
            )
            if len(matched) >= limit:
                break
        return matched

    def _context_ledgers(
        self,
        session: Session,
        room: Room,
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        *,
        node_ids: list[str],
        resolved: list[str],
        discovered_clues: list[dict[str, Any]],
        hook_events: list[dict[str, Any]],
        actors: list[dict[str, Any]] | None = None,
        npcs: list[dict[str, Any]] | None = None,
        scene_json: dict[str, Any] | None = None,
        worldbook: list[dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """确定性派生四本台账：人物 / 事实 / 世界观 / 伏笔。

        只搬运已有状态与 run sheet，不发明内容、不泄露未发现线索/秘密原文。
        """
        items_by_profile: dict[int, list[str]] = {}
        for actor in actors or []:
            profile_id = actor.get("profile_id")
            if profile_id is None:
                continue
            items_by_profile[int(profile_id)] = list(actor.get("items") or [])
        member_rows: list[dict[str, Any]] = []
        for member in self.repo.list_members(session, room.id):
            if member.role == "gm":
                continue
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            profile_id = member.profile_id
            items = (
                list(items_by_profile.get(int(profile_id), []))
                if profile_id is not None
                else [
                    str(item).strip()
                    for item in (sheet.get("inventory") or [])
                    if str(item).strip()
                ]
            )
            member_rows.append(
                {
                    "member_id": member.id,
                    "profile_id": profile_id,
                    "name": str(sheet.get("name") or "角色"),
                    "occupation": str(sheet.get("occupation") or ""),
                    "is_ai": bool(member.is_ai),
                    "conditions": list(sheet.get("conditions") or []),
                    "items": items,
                }
            )
        return build_story_ledgers(
            run_sheet=run_sheet,
            state=state,
            discovered_clues=discovered_clues,
            hook_events=hook_events,
            node_ids=node_ids,
            resolved=resolved,
            members=member_rows,
            npcs=npcs or [],
            scene_json=scene_json or {},
            worldbook=worldbook or [],
        )

    def _scene_keyframe(
        self,
        *,
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        current_node: dict[str, Any] | None,
        scene_json: dict[str, Any],
        scene_pressure: str,
        phase: str,
        actor_cards: list[dict[str, Any]],
        npcs: list[dict[str, Any]],
        discovered_clues: list[dict[str, Any]],
        required_facts: list[str],
        visibility: str = "table",
    ) -> dict[str, Any]:
        node = current_node or {}
        links = node.get("links") or []
        affordances = [
            str(link.get("bridge") or link.get("to") or "").strip()
            for link in links
            if str(link.get("bridge") or link.get("to") or "").strip()
        ]
        ending_choices = node.get("ending_choices") or []
        for choice in ending_choices:
            text = str(
                choice.get("narrative") or choice.get("label") or choice.get("choice") or ""
            ).strip()
            if text:
                affordances.append(text)
        speakers = []
        for actor in actor_cards:
            voice = actor.get("voice") if isinstance(actor.get("voice"), dict) else {}
            if voice:
                speakers.append({"name": actor.get("name", ""), "voice": voice})
        for npc in npcs:
            voice = npc.get("voice") if isinstance(npc.get("voice"), dict) else {}
            if voice:
                speakers.append({"name": npc.get("name", ""), "voice": voice})
        guidance = node.get("guidance") or {}
        max_chars: int | None = None
        if settings.narration_pressure_cap_enabled:
            if phase == "ending":
                max_chars = int(settings.narration_ending_max_chars)
            else:
                max_chars = int(
                    {
                        "high": settings.narration_high_max_chars,
                        "normal": settings.narration_normal_max_chars,
                        "low": settings.narration_low_max_chars,
                    }.get(scene_pressure, settings.narration_normal_max_chars)
                )
        raw_keyframe = {
            "node_id": str(node.get("id") or ""),
            "location": str(
                scene_json.get("name") or node.get("title") or ""
            ),
            "scene_id": str(node.get("scene_id") or ""),
            "clock_min": int(state.get("clock_min", 0) or 0),
            "present_characters": [
                item.get("name", "") for item in actor_cards if item.get("name")
            ],
            "present_npcs": [
                item.get("name", "") for item in npcs if item.get("name")
            ],
            "node_title": str(node.get("title") or ""),
            "objective": str(guidance.get("story") or guidance.get("standard") or ""),
            "beats": {
                "done": int(node.get("beats_done", 0) or 0),
                "required": int(node.get("beats_required", 1) or 1),
            },
            "required_facts": list(required_facts),
            "known_fact_texts": [
                str(clue.get("text") or "")
                for clue in discovered_clues[-8:]
                if str(clue.get("text") or "").strip()
            ],
            "san_triggers": list(node.get("san_triggers") or []),
            "affordances": affordances,
            "ending_choices": list(ending_choices),
            "forbidden_reveals": [
                "gm_truth",
                "未发现线索原文",
                "其他角色的 secret_line",
                "未发生的后续节点内容",
            ],
            "pressure": scene_pressure,
            "speakers": speakers,
            "character_briefs": list(
                (
                    node.get("scene_card")
                    if isinstance(node.get("scene_card"), dict)
                    else {}
                ).get("character_briefs")
                or []
            ),
            "closing_rule": (
                "结局叙事完整收束，不抛问句"
                if phase == "ending"
                else "常规回合最后一句必须是开放问句，不列选项菜单"
            ),
            "style_guide": (
                run_sheet.get("style_guide")
                if isinstance(run_sheet.get("style_guide"), dict)
                else {}
            ),
        }
        return enrich_scene_keyframe(
            raw_keyframe,
            phase=phase,
            visibility=visibility,
            max_chars=max_chars,
        )

    def _party_inventory_for_context(
        self, session: Session, room: Room
    ) -> list[dict[str, Any]]:
        """全队角色当前实际随身物品；用于物品归属核对，不改变公开可见性。"""
        result: list[dict[str, Any]] = []
        for member in self.repo.list_members(session, room.id):
            if member.role == "gm" or not member.profile_id:
                continue
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            names = [
                str(item).strip()
                for item in (sheet.get("inventory") or [])
                if str(item).strip()
            ]
            for item in self.repo.list_items(
                session,
                room.id,
                profile_id=member.profile_id,
                include_public=False,
            ):
                if item.container == "personal" and item.status == "active":
                    if item.name not in names:
                        names.append(item.name)
            result.append(
                {
                    "profile_id": member.profile_id,
                    "name": str(sheet.get("name") or "角色"),
                    "items": names,
                    "voice": (
                        dict(sheet.get("voice"))
                        if isinstance(sheet.get("voice"), dict)
                        else {}
                    ),
                }
            )
        return result

    @staticmethod
    def _triggered_hooks_for_context(
        run_sheet: dict,
        room_character: Any,
        state: dict,
        *,
        play_mode: str = "roleplay",
    ) -> list[dict[str, Any]]:
        injection = str(
            getattr(room_character, "story_injection", "") or "story_agent"
        )
        if character_visibility_policy(play_mode, injection) != "visible":
            return []
        sheet = active_sheet(room_character) if room_character is not None else {}
        status = state.get("hook_status") or {}
        resolutions = state.get("hook_resolutions") or {}
        result: list[dict[str, Any]] = []
        for event in run_sheet.get("hook_events") or []:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            field = str(event.get("field") or "")
            value = str(sheet.get(field) or "").strip()
            if not event_id or not field or not value or event_id not in status:
                continue
            result.append(
                {
                    "id": event_id,
                    "field": field,
                    "value": value,
                    "text": str(event.get("text") or "").replace("{value}", value),
                    "status": status.get(event_id) or "active",
                    "resolved": ((resolutions.get(event_id) or {}).get("status") or ""),
                }
            )
        return result

    def _npcs_for_context(
        self,
        run_sheet: dict,
        trust_map: dict,
        ruleset_id: str,
        npc_positions: dict | None = None,
    ) -> list[dict[str, Any]]:
        """按模式生成 NPC 上下文。

        CoC 只暴露当前信任层允许的 knowledge，且永远不把 secret 原文交给
        LLM；其他模式保持原有完整知识结构。
        """
        is_coc = ruleset_id == "coc7e"
        if not isinstance(trust_map, dict):
            trust_map = {}
        positions = npc_positions if isinstance(npc_positions, dict) else {}
        trust_policy = (
            run_sheet.get("npc_trust_policy")
            if isinstance(run_sheet.get("npc_trust_policy"), dict)
            else {}
        )
        npcs: list[dict[str, Any]] = []
        for npc in run_sheet.get("npcs", []):
            if not is_coc:
                npcs.append(
                    {
                        "id": npc.get("id"),
                        "name": npc.get("name"),
                        "role": npc.get("role"),
                        "goal": npc.get("goal", ""),
                        "attitude": npc.get("attitude", ""),
                        "knowledge": npc.get("knowledge", []),
                        "secret": npc.get("secret", ""),
                        "items": list(npc.get("items") or []),
                        "reluctance": list(npc.get("reluctance") or []),
                        "relations": list(npc.get("relations") or []),
                        "knowledge_tiers": list(npc.get("knowledge_tiers") or []),
                        "truth_ref": str(npc.get("truth_ref") or ""),
                        "voice": (
                            dict(npc.get("voice"))
                            if isinstance(npc.get("voice"), dict)
                            else {}
                        ),
                        "position": positions.get(str(npc.get("id") or "")),
                    }
                )
                continue
            npc_id = str(npc.get("id") or "")
            trust = int(trust_map.get(npc_id) or 0)
            behavior = behavior_for_trust(trust, trust_policy)
            behavior_text = (
                str((behavior or {}).get("text") or "")
                .replace("{npc}", str(npc.get("name") or npc_id))
                .replace("{trust}", trust_label(trust))
            )
            npcs.append(
                {
                    "id": npc.get("id"),
                    "name": npc.get("name"),
                    "role": npc.get("role"),
                    "goal": npc.get("goal", ""),
                    "attitude": npc.get("attitude", ""),
                    "trust": trust,
                    "trust_label": trust_label(trust),
                    "behavior": (behavior or {}).get("id"),
                    "behavior_text": behavior_text,
                    "position": positions.get(npc_id),
                    "knowledge": knowledge_for_trust(npc, trust),
                    # NPC 实际持有的物品（如钥匙）；叙事不得凭空转移。
                    "items": list(npc.get("items") or []),
                    "reluctance": list(npc.get("reluctance") or []),
                    "relations": list(npc.get("relations") or []),
                    "truth_ref": str(npc.get("truth_ref") or ""),
                    "voice": (
                        dict(npc.get("voice"))
                        if isinstance(npc.get("voice"), dict)
                        else {}
                    ),
                    # 只告诉模型“有秘密”，不提供原文；防止改写泄露。
                    "has_secret": bool(npc.get("secret")),
                }
            )
        return npcs

    def _current_node(self, run_sheet: dict, state: dict) -> dict | None:
        current_id = state.get("current_node_id")
        for node in run_sheet.get("key_nodes", []):
            if node.get("id") == current_id:
                node_dynamic = (
                    node.get("dynamic")
                    if isinstance(node.get("dynamic"), dict)
                    else {}
                )
                is_new_direction_node = (
                    str(node_dynamic.get("role") or "") == "new_mainline"
                    or str(node_dynamic.get("branch_mode") or "")
                    in {"fork", "ending"}
                )
                return {
                    "id": node.get("id"),
                    "title": node.get("title"),
                    # recovery 节点带 kind/summary，便于模型把它讲成过渡而不是新目标。
                    "kind": node.get("kind"),
                    "summary": node.get("summary", ""),
                    "scene_id": node.get("scene_id"),
                    "recommended_capabilities": node.get(
                        "recommended_capabilities", []
                    ),
                    "required_facts": list(node.get("required_facts") or []),
                    # 只给当前节点可发现的线索 id，避免模型编造 id。
                    "clue_ids": [
                        str(clue.get("id"))
                        for clue in (run_sheet.get("clues") or [])
                        if clue.get("node_id") == node.get("id")
                    ],
                    # 线索来源元数据：提示模型证词必须来自在场角色/NPC，文档可能需道具。
                    "clue_details": [
                        {
                            "id": str(clue.get("id")),
                            "tier": str(clue.get("tier") or "core"),
                            "source_group": str(clue.get("source_group") or ""),
                            "source_npc": str(clue.get("source_npc") or ""),
                            "source_character": str(
                                clue.get("source_character") or ""
                            ),
                            "requires_item": str(clue.get("requires_item") or ""),
                            "source_note": str(clue.get("source_note") or ""),
                            "reveal_terms": [
                                str(item)
                                for item in (clue.get("reveal_terms") or [])
                                if str(item).strip()
                            ],
                            "discovered": str(clue.get("id"))
                            in set(state.get("clues") or []),
                        }
                        for clue in (run_sheet.get("clues") or [])
                        if clue.get("node_id") == node.get("id")
                    ],
                    "links": node.get("links", []),
                    # 终局节点的显式选择；规划器必须用它填 resolve_node.choice，
                    # 不能只靠叙事关键词猜结局。
                    "ending_choices": (
                        available_ending_choices(run_sheet, state)
                        if not node.get("links") and not is_new_direction_node
                        else []
                    ),
                    # 新走向节点：结算后由动态分支 Agent 按需续写/收束，不算预设终局。
                    "new_direction_node": is_new_direction_node,
                    "new_direction_mode": (
                        str(node_dynamic.get("branch_mode") or "")
                        if is_new_direction_node
                        else ""
                    ),
                    # 运行期受控扩展能力：提示规划器何时可以提议 dynamic_node/ending。
                    "dynamic_node_available": (
                        bool(node.get("links"))
                        or bool(settings.story_dynamic_branch_enabled)
                    )
                    and max(
                        0,
                        int(settings.story_dynamic_node_max or 0)
                        - len(state.get("dynamic_nodes_created") or []),
                    )
                    > 0
                    and not state.get("ending_id")
                    and not is_new_direction_node,
                    "dynamic_nodes_remaining": max(
                        0,
                        int(settings.story_dynamic_node_max or 0)
                        - len(state.get("dynamic_nodes_created") or []),
                    ),
                    "dynamic_ending_available": (
                        not node.get("links")
                        and not run_sheet.get("endings")
                        and not is_new_direction_node
                    ),
                    "guidance": node.get("guidance", {}),
                    "san_triggers": [
                        item
                        for item in (run_sheet.get("san_triggers") or [])
                        if isinstance(item, dict)
                        and str(item.get("node_id") or "") == str(node.get("id") or "")
                    ],
                    # 多拍场景：模型需要知道本节点还要推进几拍，避免一轮写完。
                    "beats_required": max(1, int(node.get("beats_required") or 1)),
                    "beats_done": int(
                        (state.get("node_beats") or {}).get(str(node.get("id")), 0) or 0
                    ),
                    # 节奏推导需要显式压力与战斗标记；漏掉会让所有节点都退回 normal。
                    "pressure": node.get("pressure"),
                    "combat": bool(node.get("combat")),
                    "scene_card": (
                        dict(node.get("scene_card"))
                        if isinstance(node.get("scene_card"), dict)
                        else {}
                    ),
                }
        return None

    @staticmethod
    def _dedupe_retrieval(
        retrieval: dict[str, Any], recent: list[MessageView]
    ) -> dict[str, Any]:
        """去掉与最近消息重复的检索项；只影响 retrieval，不改变事件。

        同时保留 ``raw_count``：RAG 是否命中的断言应看原始命中数，
        而不是去重后的条数——被最近消息覆盖也算命中。
        """
        items = list(retrieval.get("items") or [])
        result = dict(retrieval)
        result["raw_count"] = len(items)
        result["removed_items"] = []
        if not items:
            return result
        recent_texts = [
            message.text.strip() for message in recent if message.text.strip()
        ]
        kept: list[dict[str, Any]] = []
        removed_items: list[dict[str, Any]] = []
        for item in items:
            text = str(item.get("text") or "").strip()
            probe = text[:80]
            duplicate = bool(probe) and any(
                probe in recent_text or recent_text[:80] in text
                for recent_text in recent_texts
            )
            if duplicate:
                removed_items.append(
                    {
                        "event_id": item.get("event_id"),
                        "seq": item.get("seq"),
                        "type": item.get("type"),
                        "text_hash": item.get("text_hash")
                        or sha256_text(str(item.get("text") or "")),
                        "reason": "recent_message",
                    }
                )
                continue
            kept.append(item)
        removed = len(items) - len(kept)
        if removed <= 0:
            return result
        result["items"] = kept
        result["count"] = len(kept)
        result["deduped"] = removed
        result["removed_items"] = removed_items
        return result

    def _recent_check(
        self,
        session: Session,
        room: Room,
        room_character: Any,
    ) -> dict[str, Any]:
        """最近一次仍可补救的失败检定，供规划阶段判断花幸运/推骰。"""
        if room_character is None:
            return {}
        member_id = str(getattr(room_character, "member_id", "") or "")
        if not member_id:
            return {}
        for event in reversed(self.repo.list_events(session, room.id)):
            if str(event.get("type") or "") not in {
                "check.resolved",
                "check.hidden",
                "check.pushed",
                "check.luck_spent",
            }:
                continue
            payload = dict(event.get("payload") or {})
            if str(payload.get("actor_member_id") or "") != member_id:
                continue
            if str(event.get("type") or "") == "check.luck_spent":
                # 已经花幸运补救成功，不再提示旧失败。
                return {}
            # 最近一次检定必须先可补救；已经被后来检定覆盖时不再提示旧结果。
            if payload.get("hidden") or payload.get("kind") not in {
                "skill",
                "characteristic",
            }:
                return {}
            quote = payload.get("luck_spend")
            luck_spend = dict(quote) if isinstance(quote, dict) else None
            pushable = bool(payload.get("pushable"))
            if not pushable and not (luck_spend and luck_spend.get("eligible")):
                return {}
            return {
                "skill": str(payload.get("skill") or ""),
                "kind": str(payload.get("kind") or ""),
                "roll": payload.get("roll"),
                "target": payload.get("target"),
                "degree": payload.get("degree"),
                "luck_spend": luck_spend,
                "pushable": pushable,
                "turn_id": str(payload.get("turn_id") or ""),
            }
        return {}

    @staticmethod
    def _private_terms(session: Session, room: Room) -> list[str]:
        """所有房间角色的暗线原文；用于检索证据的生成前脱敏。"""
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all()
        terms: list[str] = []
        truth = str((room.run_sheet_json or {}).get("gm_truth") or "").strip()
        # gm_truth 属于生成包内容；运行期只读引用，不被 overlay 改写。
        if len(truth) >= 4:
            terms.append(truth)
        for row in rows:
            secret = str((row.state_json or {}).get("secret_line") or "").strip()
            if len(secret) >= 4 and secret not in terms:
                terms.append(secret)
        return terms

    @staticmethod
    def _redact_text(text: str, terms: list[str]) -> str:
        for term in terms:
            if term in text:
                text = text.replace(term, "……")
        return text

    @classmethod
    def _redact_messages(
        cls, messages: list[MessageView], terms: list[str]
    ) -> tuple[list[MessageView], int]:
        """最近消息里出现暗线原文时同样先脱敏，再进入 prompt。"""
        if not messages or not terms:
            return messages, 0
        redacted = 0
        cleaned: list[MessageView] = []
        for message in messages:
            text = str(message.text or "")
            new_text = cls._redact_text(text, terms)
            if new_text != text:
                redacted += 1
                message = replace(message, text=new_text)
            cleaned.append(message)
        return cleaned, redacted

    @classmethod
    def _redact_retrieval(
        cls, retrieval: dict[str, Any], terms: list[str]
    ) -> dict[str, Any]:
        """检索证据中出现暗线原文时替换为省略号。

        这是生成前的第一道护栏；生成后的 NarrationGuard 仍然保留，
        两层都防止秘密原文被公开叙事复述。
        """
        items = list(retrieval.get("items") or [])
        if not items or not terms:
            return retrieval
        redacted = 0
        cleaned: list[dict[str, Any]] = []
        redacted_seqs: set[Any] = set()
        for item in items:
            text = str(item.get("text") or "")
            new_text, hits = _rag_redact_text(text, terms)
            if hits > 0 and new_text != text:
                redacted += 1
                redacted_seqs.add(item.get("seq"))
                item = {
                    **item,
                    "text": new_text,
                    "text_hash": sha256_text(new_text),
                    "redacted": True,
                }
            cleaned.append(item)
        if not redacted:
            return retrieval
        result = dict(retrieval)
        result["items"] = cleaned
        result["redacted"] = redacted
        candidates = [
            (
                {**item, "redacted": True}
                if isinstance(item, dict) and item.get("seq") in redacted_seqs
                else item
            )
            for item in (retrieval.get("candidates") or [])
        ]
        result["candidates"] = candidates
        return result

    @staticmethod
    def _trim_memory(
        items: list[dict[str, Any]], budget: int
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """按字符预算保留最近的摘要/亮点；至少保留最新一条。"""
        kept: list[dict[str, Any]] = []
        used = 0
        trimmed = 0
        for item in reversed(items):
            size = len(json.dumps(item, ensure_ascii=False))
            if kept and used + size > max(0, budget):
                trimmed += 1
                continue
            kept.append(item)
            used += size
        kept.reverse()
        return kept, {"chars": used, "trimmed": trimmed}

    def _fit_messages(
        self,
        messages: list[MessageView],
        *,
        include_digest: bool = True,
        full_limit: int | None = None,
    ) -> tuple[list[dict], dict]:
        """最近 N 条保留全文，更早窗口内消息压成短摘要；保留时间顺序。"""
        limit = max(1, int(full_limit or self.recent_full_messages))
        full_count = max(1, min(limit, len(messages) or limit))
        recent = messages[-full_count:]
        digest_limit = (
            max(0, self.recent_limit - full_count) if include_digest else 0
        )
        older = messages[:-full_count][-digest_limit:] if digest_limit else []

        digest: list[dict[str, Any]] = []
        for message in older:
            text = message.text.strip()
            if len(text) > self.digest_chars:
                text = text[: self.digest_chars].rstrip() + "…"
            if text:
                digest.append({"role": message.role, "text": text, "digest": True})

        # 最近 N 条仍在字符预算内尽量保留全文。
        included: list[dict[str, Any]] = []
        used = 0
        truncated = False
        for message in reversed(recent):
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
        combined = digest + included
        return combined, {
            "recent_limit": self.recent_limit,
            "recent_full_messages": full_count,
            "include_digest": bool(include_digest),
            "message_budget_chars": self.char_budget,
            "included_messages": len(combined),
            "full_messages": len(included),
            "digest_messages": len(digest),
            "digest_chars": self.digest_chars,
            "used_chars": used,
            "truncated": truncated,
        }
