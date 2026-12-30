"""线索发现、钩子、结论、道具创建/发放/使用/分享等物品线索工具插件。

P1-2 从 `app/tools/registry.py` 拆出的工具插件：通过 Mixin 挂载到 ToolRegistry，
handler 仍由统一 Policy Guard 与 schema 校验保护。
"""

from __future__ import annotations


import copy
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from jsonschema import ValidationError, validate
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.check_service import CheckService
from app.application.effect_service import EffectService, new_proposal_id
from app.application.item_agent_service import ItemAgentService
from app.application.item_settlement_service import ItemSettlementService
from app.application.secret_thread_service import SecretThreadService
from app.application.trait_service import TraitRejected, TraitService
from app.domain.story_ledgers import normalize_world_change_zone
from app.domain.session_overlay import (
    ensure_overlay,
    record_generated_ending,
    record_runtime_link,
    record_runtime_node,
)
from app.config import settings
from app.domain.coc_intents import prepare_check_args, resolve_coc_check
from app.domain.coc_skills import (
    SOCIAL_APPROACH_SKILLS,
    best_social_approach,
    skill_base,
)
from app.domain import combat as combat_rules
from app.rulesets.coc7e.combat import (
    COMBAT_RULES,
    DEFAULT_ENEMY_PROFILE,
    resolve_opposed_attack,
)
from app.domain.content import ContentPack
from app.domain.narration_pacing import scene_pressure_for
from app.domain.effects import EffectChange, EffectProposal, proposal_from_payload
from app.domain.coc_madness import (
    RECOVERY_RULES,
    pick_bout,
    pick_long_term,
    schedule_bout,
)
from app.application.madness_service import MadnessService
from app.domain.item_visibility import (
    item_capacity,
    public_item_visible,
    record_clue_participant,
    record_node_participant,
)
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import Effect
from app.domain.rulesets.states import state_from_result
from app.domain.story_graph import (
    available_ending_choices,
    condition_matches,
    ending_choice_options,
    ending_kind,
    ending_title,
    infer_ending_choice,
    is_failure,
    is_success,
    record_resolution,
    resolve_outcome,
    select_ending,
    select_next_link,
)
from app.application.analytics_service import AnalyticsService
from app.tools.policy import (
    HOST_AGENT,
    ToolPolicyGuard,
    visible_tool_names,
)
from app.application.keeper_policy import (
    all_behavior_flag_names,
    apply_failure_forward,
    behavior_flag_names,
    behavior_for_trust,
    failure_forward_clock_minutes,
    knowledge_for_trust,
    trust_label,
)
from app.application.dynamic_branch_service import DynamicBranchService
from app.application.story_chain_quality_service import (
    build_chain_quality_report,
    evaluate_chain_generation_candidate,
)
from app.application.replan_service import (
    apply_recovery_cost,
    choose_recovery_link,
    consume_recovery_availability,
    is_dynamic_node,
    is_recovery_node,
    materialize_branch_nodes,
    materialize_dynamic_node,
    materialize_recovery_node,
    replan_eligible,
)
from app.domain.dynamic_branch import (
    BRANCH_MODE_ENDING,
    BRANCH_MODE_FORK,
    BRANCH_MODE_RETURN,
    NEW_MAINLINE_MODES,
    active_branch,
    allocate_branch_id,
    archive_mainline_path,
    authorize_branch_facts,
    branch_role_for_mode,
    branch_room_count,
    build_branch_summary,
    extend_branch_nodes,
    finish_branch,
    mark_branch_fact_discovered,
    normalize_branch_mode,
    record_branch_fact,
    record_branch_turn,
    restore_temp_branch_state,
    set_branch_ending,
    snapshot_pre_fork_state,
    snapshot_temp_branch_state,
    start_or_extend_branch,
    suspend_active_branch,
)
from app.domain.play_mode import (
    character_hidden_terms,
    character_visibility_policy,
    room_play_mode,
)
from app.domain.story_chain import (
    CHAIN_MODE_PERSISTENT,
    CHAIN_MODE_TEMP,
    append_chain_nodes,
    create_child_chain,
    finish_chain,
    get_chain,
    story_chain_enabled,
    story_chain_policy,
    temporary_branch_enabled,
    update_chain,
)
from app.domain.story_foreshadow import (
    apply_foreshadow_ops,
    check_foreshadow_overdue,
    mark_foreshadow_paid_for_conclusions,
    mark_foreshadow_paid_for_hook,
)
from app.infrastructure.db.models import Room, RoomCharacter, RoomMember, Scene, utcnow
from app.infrastructure.db.repository import GameRepository
from app.rulesets.custom_d100.common import active_sheet

class ItemClueToolPlugin:
    """线索发现、钩子、结论、道具创建/发放/使用/分享等物品线索工具插件。"""

    plugin_id = "items"
    handler_keys = ('discover_clue', 'hook_action', 'form_conclusion', 'item_agent_create', 'grant_item', 'use_item', 'share_item')
    handler_methods = (
        '_player_has_item',
        '_member_with_pregen',
        '_clue_source_ready',
        '_grant_clue',
        '_reveal_node_clues',
        '_handle_discover_clue',
        '_handle_hook_action',
        '_handle_form_conclusion',
        '_item_record_visibility',
        '_resolve_personal_owner',
        '_item_event_visibility',
        '_handle_item_agent_create',
        '_ensure_personal_capacity',
        '_handle_grant_item',
        '_handle_use_item',
        '_handle_share_item',
        '_append_item_a2a',
    )

    def _player_has_item(self, ctx: GameContext, item_name: str) -> bool:
        """确定性检查：当前玩家能否实际拿出指定物品（个人持有或公共可见）。"""
        state = self._scene_state(ctx)
        profile_id = ctx.member.profile_id
        items = self.repo.list_items(
            ctx.session,
            ctx.room.id,
            profile_id=profile_id,
            include_public=True,
        )
        for item in items:
            if item.status != "active" or item.name != item_name:
                continue
            if item.container == "personal":
                if profile_id is not None and item.owner_profile_id == profile_id:
                    return True
                continue
            if item.container == "public":
                if item.visibility.startswith("player:") and item.visibility != f"player:{profile_id}":
                    continue
                if public_item_visible(state, item.node_id, profile_id, item.clue_id):
                    return True
        return False

    def _member_with_pregen(
        self, ctx: GameContext, pregen_id: str
    ) -> tuple[Any, str, list[str]] | None:
        """按预设角色 id 找房间内正在扮演该角色的成员与可称呼别名。"""
        target = str(pregen_id or "").strip()
        if not target:
            return None
        for member in self.repo.list_members(ctx.session, ctx.room.id):
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            candidate_ids = {
                str(sheet.get("_pregen_id") or "").strip(),
            }
            if target not in candidate_ids:
                continue
            name = str(sheet.get("name") or "角色")
            aliases = {
                target,
                name,
                name.split("·", 1)[0].strip(),
                str(sheet.get("occupation") or "").strip(),
            }
            aliases.discard("")
            return member, name, sorted(aliases)
        return None

    def _clue_source_ready(
        self,
        ctx: GameContext,
        clue: dict[str, Any],
        state: dict[str, Any],
        outcome: str,
    ) -> tuple[bool, str]:
        """线索来源与当前场景/在场角色/检定结果匹配校验。"""
        requires_item = str(clue.get("requires_item") or "").strip()
        if requires_item and not self._player_has_item(ctx, requires_item):
            return False, f"缺少线索对应的物品：{requires_item}"
        action_text = str(ctx.action or "")
        source_keywords = [
            str(item).strip()
            for item in (clue.get("source_keywords") or [])
            if str(item).strip()
        ]
        if source_keywords and not any(
            keyword in action_text for keyword in source_keywords
        ):
            return (
                False,
                "线索来源与当前行动不匹配（需要涉及："
                + "、".join(source_keywords[:4])
                + "）",
            )
        source_npc = str(clue.get("source_npc") or "").strip()
        if source_npc:
            npc = next(
                (
                    item
                    for item in (ctx.run_sheet.get("npcs") or [])
                    if str(item.get("id")) == source_npc
                ),
                None,
            )
            if npc is None:
                return False, f"线索来源 NPC 不存在：{source_npc}"
            npc_name = str(npc.get("name") or "")
            talked = False
            for item in ctx.turn_tools:
                if item.get("tool") != "npc_talk" or not item.get("ok"):
                    continue
                result = item.get("result") if isinstance(item.get("result"), dict) else {}
                if str(result.get("npc_id") or "") != source_npc:
                    continue
                check = result.get("check") if isinstance(result.get("check"), dict) else result
                if str(check.get("state") or "") in {"success", "critical_success"}:
                    talked = True
                    break
            name_mentioned = bool(
                npc_name
                and (
                    npc_name in action_text
                    or npc_name.split("太太", 1)[0] in action_text
                )
            )
            if not talked and not (name_mentioned and is_success(outcome)):
                return False, f"需要先与「{npc_name or source_npc}」成功交涉才能获得该证词"
        source_character = str(clue.get("source_character") or "").strip()
        if source_character:
            found = self._member_with_pregen(ctx, source_character)
            if found is None:
                return False, "该证词涉及的角色当前不在队伍中，无法获得"
            source_member, source_name, aliases = found
            if not source_member.is_ai and source_member.id != ctx.member.id:
                return False, f"不能替其他真人角色「{source_name}」发言或作证"
            if source_member.id != ctx.member.id and not any(
                alias and alias in action_text for alias in aliases
            ):
                return False, f"需要先向「{source_name}」询问并成功检定"
            if not is_success(outcome):
                return False, "检定失败，不能获得该证词"
        return True, ""

    def _grant_clue(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        clue: dict[str, Any],
        *,
        outcome: str,
        source: str,
    ) -> dict[str, Any]:
        clue_id = str(clue.get("id") or "")
        known = set(state.get("clues") or [])
        known.add(clue_id)
        state["clues"] = sorted(known)
        if str(clue.get("origin") or "") == "branch":
            mark_branch_fact_discovered(state, clue_id)
        record_clue_participant(state, clue_id, ctx.member.profile_id)
        quality = "critical" if outcome == "critical_success" else "standard"
        bonus_detail = (
            str(clue.get("critical_detail") or "").strip()
            if quality == "critical"
            else ""
        )
        meta = dict(state.get("clue_meta") or {})
        meta[clue_id] = {
            "outcome": outcome,
            "quality": quality,
            "bonus_detail": bonus_detail,
        }
        state["clue_meta"] = meta
        # 公开事件只带玩家可读线索字段，不泄露内部 node_id / 结论映射。
        public_clue = {
            key: value
            for key, value in clue.items()
            if key
            not in {
                "node_id",
                "conclusion_ids",
                "source_npc",
                "source_character",
                "source_note",
            }
        }
        payload: dict[str, Any] = {
            "clue": public_clue,
            "source": source,
            "outcome": outcome,
            "quality": quality,
        }
        if bonus_detail:
            payload["bonus_detail"] = bonus_detail
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "clue.discovered",
            "table",
            ctx.visibility or "table",
            "ai",
            None,
            payload,
        )
        return {"clue": clue, "quality": quality, "bonus_detail": bonus_detail}

    def _reveal_node_clues(
        self,
        ctx: GameContext,
        node: dict[str, Any],
        node_id: str,
        state: dict[str, Any],
        outcome: str,
        *,
        source: str = "node_beat",
    ) -> list[dict[str, Any]]:
        """按检定结果发放节点线索：成功给核心线索，大成功可多给/带额外细节。

        奖励线索默认需玩家主动发现；但若玩家行动命中该线索的
        trigger_keywords，或大成功且线索无额外门槛，则随成功自动揭示。
        """
        if not is_success(outcome):
            return []
        known = set(state.get("clues") or [])
        action_text = str(ctx.action or "")
        core_eligible: list[dict[str, Any]] = []
        reward_eligible: list[dict[str, Any]] = []
        for clue in ctx.run_sheet.get("clues") or []:
            if str(clue.get("node_id") or "") != node_id:
                continue
            clue_id = str(clue.get("id") or "")
            if not clue_id or clue_id in known:
                continue
            tier = str(clue.get("tier") or "core")
            ok, reason = self._clue_source_ready(ctx, clue, state, outcome)
            if not ok:
                if clue.get("source_keywords"):
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "clue.source_rejected",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "clue_id": clue_id,
                            "reason": reason,
                            "action": str(ctx.action or "")[:160],
                            "source": "auto_reveal",
                            "turn_id": ctx.turn_id,
                        },
                        canon=False,
                    )
                continue
            if tier == "core":
                core_eligible.append(clue)
                continue
            trigger_keywords = [
                str(item).strip()
                for item in (clue.get("trigger_keywords") or [])
                if str(item).strip()
            ]
            matched = (
                any(keyword in action_text for keyword in trigger_keywords)
                if trigger_keywords
                else outcome == "critical_success"
            )
            if matched:
                reward_eligible.append(clue)
        eligible = core_eligible + reward_eligible
        if not eligible:
            return []
        limit = 2 if outcome == "critical_success" else 1
        discovered: list[dict[str, Any]] = []
        for clue in eligible[:limit]:
            known.add(str(clue.get("id") or ""))
            state["clues"] = sorted(known)
            discovered.append(
                self._grant_clue(
                    ctx,
                    state,
                    clue,
                    outcome=outcome,
                    source=source,
                )
            )
        return discovered

    def _handle_discover_clue(self, ctx: GameContext, args: dict) -> dict:
        clue_id = str(args.get("clue_id") or "").strip()
        if not clue_id:
            raise ValueError("缺少 clue_id")
        state = self._scene_state(ctx)
        clue = next(
            (
                item
                for item in (ctx.run_sheet.get("clues") or [])
                if str(item.get("id")) == clue_id
            ),
            None,
        )
        if clue is None:
            raise ValueError(f"线索不存在：{clue_id}")
        known = set(state.get("clues") or [])
        if clue_id in known:
            return {"clue": clue, "already_known": True}
        current = str(state.get("current_node_id") or "")
        resolved = set(state.get("resolved_nodes") or [])
        node_id = str(clue.get("node_id") or "")
        if node_id and node_id != current and node_id not in resolved:
            raise ValueError("当前场景还没有这条线索")
        outcome = resolve_outcome(requested=None, check_states=ctx.check_states)
        if is_failure(outcome):
            raise ValueError("检定失败，本轮不能获得新线索")
        ready, reason = self._clue_source_ready(ctx, clue, state, outcome)
        if not ready:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "clue.source_rejected",
                "dm",
                "dm",
                "system",
                None,
                {
                    "clue_id": clue_id,
                    "reason": reason,
                    "action": str(ctx.action or "")[:160],
                    "source": str(args.get("source") or ""),
                    "turn_id": ctx.turn_id,
                },
                canon=False,
            )
            raise ValueError(reason)
        granted = self._grant_clue(
            ctx,
            state,
            clue,
            outcome=outcome,
            source=str(args.get("source") or ""),
        )
        self._save_scene_state(ctx, state)
        return {
            "clue": clue,
            "already_known": False,
            "outcome": outcome,
            "quality": granted["quality"],
            "bonus_detail": granted["bonus_detail"],
        }

    def _handle_hook_action(self, ctx: GameContext, args: dict) -> dict:
        """玩家明确处理某个背景钩子：救援、保护、放弃或调查。

        这是结局判定依据，不能只靠故事 Agent 在叙事里“说救过了”。
        """
        hook_state = self._scene_state(ctx)
        branch_now = active_branch(hook_state)
        if (
            branch_now is not None
            and normalize_branch_mode(branch_now.get("mode")) == BRANCH_MODE_RETURN
        ):
            raise ValueError(
                "TEMPORARY_BRANCH_HOOK_BLOCKED: 临时发散分支不得改写角色钩子/flag，请回到主线后处理"
            )
        event_id = str(args.get("event_id") or "").strip()
        approach = str(args.get("approach") or "").strip()
        allowed = {
            "rescue": "rescued",
            "protect": "protected",
            "abandon": "abandoned",
            "investigate": "investigated",
        }
        if approach not in allowed:
            raise ValueError(f"不支持的钩子处理方式：{approach}")
        event = next(
            (
                item
                for item in (ctx.run_sheet.get("hook_events") or [])
                if str(item.get("id")) == event_id
            ),
            None,
        )
        if event is None:
            raise ValueError(f"钩子不存在：{event_id}")
        field = str(event.get("field") or "")
        sheet = active_sheet(ctx.room_character)
        value = str(sheet.get(field) or "").strip()
        if not field or not value:
            raise ValueError("该角色没有配置对应的背景钩子")

        state = self._scene_state(ctx)
        status = allowed[approach]
        resolutions = dict(state.get("hook_resolutions") or {})
        resolutions[event_id] = {
            "status": status,
            "approach": approach,
            "field": field,
            "value": value,
            "profile_id": ctx.member.profile_id,
            "member_id": ctx.member.id,
            "turn_count": int(state.get("turn_count", 0) or 0),
        }
        state["hook_resolutions"] = resolutions
        hook_status = dict(state.get("hook_status") or {})
        hook_status[event_id] = status
        state["hook_status"] = hook_status

        flags = set(state.get("flags") or [])
        if approach in {"rescue", "protect"}:
            flags.add(f"hook_rescued:{field}")
            flags.add(f"hook_rescued:{event_id}")
            flags.discard(f"hook_abandoned:{field}")
        elif approach == "abandon":
            flags.add(f"hook_abandoned:{field}")
            flags.add(f"hook_abandoned:{event_id}")
            npc_id = str(event.get("npc_id") or "")
            trust_policy = (
                ctx.run_sheet.get("npc_trust_policy")
                if isinstance(ctx.run_sheet.get("npc_trust_policy"), dict)
                else {}
            )
            betrayal_policy = (
                trust_policy.get("betrayal")
                if isinstance(trust_policy.get("betrayal"), dict)
                else {}
            )
            if npc_id and betrayal_policy.get("on_abandon_hook", True):
                # 放弃与某个 NPC 相关的钩子会直接背叛这段关系；
                # 修复要走 npc_talk 的信任回升，而不是自动恢复。
                flags.add(f"npc_betrayed:{npc_id}")
                self._write_npc_trust(
                    ctx,
                    npc_id,
                    0,
                    reason="hook_abandon",
                    flags_add=[f"npc_betrayed:{npc_id}"],
                    scene_state=state,
                )
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "npc.betrayed",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {"npc_id": npc_id, "hook_event_id": event_id},
                )
        else:
            flags.add(f"hook_investigated:{field}")
        state["flags"] = sorted(flags)

        if approach in {"rescue", "protect"}:
            # 已经处理过的钩子不再触发“人失踪/物损毁”的延迟后果。
            state["hook_pending"] = [
                item
                for item in (state.get("hook_pending") or [])
                if not (
                    isinstance(item, dict) and str(item.get("event_id")) == event_id
                )
            ]
        foreshadow_events = mark_foreshadow_paid_for_hook(
            ctx.run_sheet, state, event_id
        )
        for item in foreshadow_events:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                str(item.get("type") or "foreshadow.paid_off"),
                "dm",
                "dm",
                "system",
                None,
                {**item.get("payload", {}), "turn_id": ctx.turn_id},
                canon=True,
            )
        self._save_scene_state(ctx, state)
        payload = {
            "event_id": event_id,
            "field": field,
            "value": value,
            "approach": approach,
            "status": status,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "character.hook.resolved",
            "dm",
            "dm",
            "system",
            None,
            payload,
        )
        return payload

    def _handle_form_conclusion(self, ctx: GameContext, args: dict) -> dict:
        conclusion_id = str(args.get("conclusion_id") or "").strip()
        state = self._scene_state(ctx)
        conclusion = next(
            (
                item
                for item in (ctx.run_sheet.get("conclusions") or [])
                if str(item.get("id")) == conclusion_id
            ),
            None,
        )
        if conclusion is None:
            raise ValueError(f"结论不存在：{conclusion_id}")
        formed = dict(state.get("conclusions") or {})
        if conclusion_id in formed:
            return {"status": "already", "conclusion": conclusion}
        known = set(state.get("clues") or [])
        evidence = list(
            dict.fromkeys(str(item) for item in args.get("evidence_clue_ids") or [])
        )

        def reject(reason: str, **extra: Any) -> dict:
            payload = {"status": "insufficient", "reason": reason, **extra}
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "conclusion.rejected",
                "dm",
                "dm",
                "system",
                None,
                {
                    "conclusion_id": conclusion_id,
                    "reason": reason,
                    "evidence": evidence,
                    **extra,
                },
            )
            return payload

        missing_known = [item for item in evidence if item not in known]
        if missing_known:
            return reject("有些证据还没有获得", missing_clues=missing_known)
        pool = set(conclusion.get("evidence_pool") or conclusion.get("clue_ids") or [])
        if pool:
            invalid = [item for item in evidence if item not in pool]
            if invalid:
                return reject("这些证据不能支撑该结论", invalid_clues=invalid)
        min_evidence = max(1, int(conclusion.get("min_evidence") or 2))
        if len(evidence) < min_evidence:
            return reject("证据数量不足", need=min_evidence - len(evidence))
        evidence_groups = conclusion.get("evidence_groups")
        if isinstance(evidence_groups, list) and evidence_groups:
            group_by_clue: dict[str, str] = {}
            for group in evidence_groups:
                if not isinstance(group, dict):
                    continue
                group_id = str(
                    group.get("id")
                    or ",".join(str(item) for item in (group.get("source_groups") or []))
                    or "group"
                )
                for clue_id in group.get("clue_ids") or []:
                    group_by_clue[str(clue_id)] = group_id
            groups = {
                group_by_clue.get(clue_id, f"source:{clue_id}")
                for clue_id in evidence
            }
        else:
            groups = {
                str((item or {}).get("source_group") or "unknown")
                for item in (ctx.run_sheet.get("clues") or [])
                if str(item.get("id")) in evidence
            }
        need_groups = max(1, int(conclusion.get("independent_groups") or 2))
        if len(groups) < need_groups:
            return reject(
                "证据来源过于单一",
                need_groups=need_groups - len(groups),
                groups=sorted(groups),
            )
        formed[conclusion_id] = {
            "status": "inferred",
            "evidence": evidence,
            "reasoning": str(args.get("reasoning") or "")[:500],
            "at": utcnow().isoformat(),
        }
        state["conclusions"] = formed
        unlocks = conclusion.get("unlocks")
        flags = set(state.get("flags") or [])
        if isinstance(unlocks, dict):
            for flag in unlocks.get("flags") or []:
                flags.add(str(flag))
        elif isinstance(unlocks, list):
            for flag in unlocks:
                flags.add(str(flag))
        state["flags"] = sorted(flags)
        foreshadow_events = mark_foreshadow_paid_for_conclusions(
            ctx.run_sheet, state, conclusion_id
        )
        for item in foreshadow_events:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                str(item.get("type") or "foreshadow.paid_off"),
                "dm",
                "dm",
                "system",
                None,
                {**item.get("payload", {}), "turn_id": ctx.turn_id},
                canon=True,
            )
        self._save_scene_state(ctx, state)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "conclusion.formed",
            "table",
            ctx.visibility or "table",
            "player",
            ctx.member.id,
            {
                "conclusion_id": conclusion_id,
                "text": conclusion.get("text", ""),
                "evidence": evidence,
                "reasoning": str(args.get("reasoning") or "")[:500],
            },
        )
        return {"status": "formed", "conclusion": conclusion}

    @staticmethod
    def _item_record_visibility(
        ctx: GameContext,
        *,
        container: str,
        owner_profile_id: int | None,
        owner_member_id: int | None = None,
        item_type: str,
        agent_visibility: str = "",
    ) -> str:
        """道具记录上的可见性必须由容器决定，不能直接沿用 Agent 输出。

        公共容器统一全队可见；个人容器只对获得者可见；AI 同伴的个人道具
        使用 member:<member_id>，不会进入其他玩家的可见事件或背包列表。
        """
        if ctx.visibility and ctx.visibility != "table":
            return ctx.visibility
        if container == "public":
            return "table"
        if owner_profile_id:
            return f"player:{owner_profile_id}"
        if owner_member_id:
            return f"member:{owner_member_id}"
        # 关键道具没有获得者时也不能落成 personal，否则公共列表会为空。
        return (
            "table" if item_type == "key_item" else str(agent_visibility or "personal")
        )

    def _resolve_personal_owner(
        self, ctx: GameContext, args: dict[str, Any]
    ) -> tuple[int | None, int | None]:
        """确定个人道具归属：支持真人 profile 或 AI 同伴 member。"""
        recipient_member_id = args.get("recipient_member_id")
        if recipient_member_id is not None:
            member = ctx.session.get(RoomMember, int(recipient_member_id))
            if member is None or member.room_id != ctx.room.id:
                raise ValueError("道具获得者不在这个房间")
            if member.is_ai:
                return None, member.id
            if member.profile_id is None:
                raise ValueError("道具获得者没有档案")
            return member.profile_id, None
        recipient_profile_id = args.get("recipient_profile_id")
        if recipient_profile_id is not None:
            pid = int(recipient_profile_id)
            if not any(
                item.profile_id == pid
                for item in self.repo.list_members(ctx.session, ctx.room.id)
            ):
                raise ValueError("道具获得者不在这个房间")
            return pid, None
        if ctx.member.is_ai or not ctx.member.profile_id:
            return None, ctx.member.id
        return ctx.member.profile_id, None

    @staticmethod
    def _item_event_visibility(
        container: str,
        *,
        owner_profile_id: int | None,
        owner_member_id: int | None,
        ctx_visibility: str = "table",
    ) -> str:
        if ctx_visibility and ctx_visibility != "table":
            return ctx_visibility
        if container == "public":
            return "table"
        if owner_profile_id:
            return f"player:{owner_profile_id}"
        if owner_member_id:
            return f"member:{owner_member_id}"
        return "personal"

    def _handle_item_agent_create(self, ctx: GameContext, args: dict) -> dict:
        """故事 Agent 调用道具 Agent 创建道具，并写入个人/公共背包。"""
        raw_type = str(args.get("item_type") or "session_item")
        item_type = "key_item" if raw_type in {"key_item", "key"} else "session_item"
        container = str(
            args.get("target_container")
            or ("public" if item_type == "key_item" else "personal")
        )
        if item_type == "key_item" and container != "public":
            raise ValueError("关键道具只能进公共背包")
        if item_type == "session_item" and container != "personal":
            raise ValueError("普通道具只能进个人背包")

        owner_profile_id: int | None = None
        owner_member_id: int | None = None
        if container == "personal":
            owner_profile_id, owner_member_id = self._resolve_personal_owner(ctx, args)
            if not owner_profile_id and not owner_member_id:
                raise ValueError("个人道具缺少获得者")
            self._ensure_personal_capacity(
                ctx, owner_profile_id=owner_profile_id, owner_member_id=owner_member_id
            )

        scene = str(args.get("scene") or (ctx.scene.name if ctx.scene else "") or "")
        payload = {
            "item_type": item_type,
            "scene": scene,
            "name": str(args.get("name") or ""),
            "description": str(args.get("description") or ""),
            "uses": args.get("uses"),
            "node_id": str(args.get("node_id") or ""),
            "clue_id": str(args.get("clue_id") or ""),
        }
        seed = int(args["seed"]) if args.get("seed") is not None else settings.dice_seed
        from app.domain.trace import current_trace_id

        request_id = f"item:{ctx.turn_id or 'na'}:{secrets.token_hex(4)}"
        identity = {
            "trace_id": (
                ctx.trace_id
                or current_trace_id()
                or f"room:{ctx.room.id}:{request_id}"
            ),
            "request_id": request_id,
            "from_agent": "story",
            "to_agent": "item",
            "task": "story.item.create",
        }
        started = time.perf_counter()
        self._append_item_a2a(ctx, "a2a.requested", {**identity, "input": payload})
        response = ItemAgentService().create(payload, seed=seed)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        status = str(response.get("status") or "failed")
        if status != "ok":
            error_code = str(response.get("error_code") or status)
            message = str(response.get("error_message") or "道具生成失败")
            self._append_item_a2a(
                ctx,
                "a2a.responded",
                {
                    **identity,
                    "status": status,
                    "error_code": error_code,
                    "error_message": message,
                    "latency_ms": latency_ms,
                    "usage": response.get("usage") or {},
                },
            )
            self._append_item_a2a(
                ctx,
                "a2a.feedback",
                {
                    **identity,
                    "verdict": "reject" if status == "rejected" else "revise",
                    "reason_code": error_code,
                    "reason_text": message,
                    "suggested_fix": "",
                    "source": "system",
                },
            )
            raise ValueError(f"{error_code}: {message}")

        output = dict(response.get("output") or {})
        uses_remaining = (
            None
            if item_type == "key_item"
            else int(output.get("uses_remaining") or args.get("uses") or 1)
        )
        item = self.repo.create_item(
            ctx.session,
            ctx.room,
            owner_profile_id=owner_profile_id,
            owner_member_id=owner_member_id,
            container=container,
            item_type=item_type,
            name=str(output.get("name") or "未命名道具")[:80],
            description=str(output.get("description") or "")[:300],
            uses_remaining=uses_remaining,
            effects=list(output.get("effects") or []),
            visibility=self._item_record_visibility(
                ctx,
                container=container,
                owner_profile_id=owner_profile_id,
                owner_member_id=owner_member_id,
                item_type=item_type,
                agent_visibility=str(output.get("visibility") or ""),
            ),
            node_id=str(output.get("node_id") or args.get("node_id") or "") or None,
            clue_id=str(output.get("clue_id") or args.get("clue_id") or "") or None,
            source_type=str(args.get("source_type") or "story_event"),
            source_id=str(args.get("source_id") or ""),
        )
        item_dict = self.repo.item_to_dict(item)
        visibility = self._item_event_visibility(
            container,
            owner_profile_id=owner_profile_id,
            owner_member_id=owner_member_id,
            ctx_visibility=ctx.visibility or "table",
        )
        channel = "table"
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.created",
            channel,
            visibility,
            "ai",
            None,
            {"item": item_dict, "turn_id": ctx.turn_id},
            canon=True,
        )
        self._append_item_a2a(
            ctx,
            "a2a.responded",
            {
                **identity,
                "status": "ok",
                "latency_ms": latency_ms,
                "usage": response.get("usage") or {},
                "validator": response.get("validator") or {"ok": True},
                "used_fallback": bool(
                    (response.get("meta") or {}).get("used_fallback")
                ),
                "meta": response.get("meta") or {},
            },
        )
        a2a = {
            **identity,
            "status": "ok",
            "latency_ms": latency_ms,
            "usage": response.get("usage") or {},
            "output": output,
            "meta": response.get("meta") or {},
        }
        return {"item": item_dict, "a2a": a2a}

    def _ensure_personal_capacity(
        self,
        ctx: GameContext,
        owner_profile_id: int | None = None,
        owner_member_id: int | None = None,
    ) -> None:
        items = self.repo.list_items(
            ctx.session,
            ctx.room.id,
            profile_id=owner_profile_id,
            member_id=owner_member_id,
            include_public=False,
            container="personal",
            status="active",
        )
        limit = item_capacity(
            ctx.pack, "personal_capacity", settings.item_personal_capacity
        )
        if len(items) >= limit:
            raise ValueError(f"个人背包已满（上限 {limit}）")

    def _handle_grant_item(self, ctx: GameContext, args: dict) -> dict:
        """直接发放道具（奖励/事件），不经过生成模型。"""
        raw_type = str(args.get("item_type") or "session_item")
        item_type = "key_item" if raw_type in {"key_item", "key"} else "session_item"
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("缺少道具名")
        container = str(
            args.get("target_container")
            or ("public" if item_type == "key_item" else "personal")
        )
        if item_type == "key_item" and container != "public":
            raise ValueError("关键道具只能进公共背包")
        if item_type == "session_item" and container != "personal":
            raise ValueError("普通道具只能进个人背包")

        owner_profile_id: int | None = None
        owner_member_id: int | None = None
        if container == "personal":
            owner_profile_id, owner_member_id = self._resolve_personal_owner(ctx, args)
            if not owner_profile_id and not owner_member_id:
                raise ValueError("个人道具缺少获得者")
            self._ensure_personal_capacity(
                ctx, owner_profile_id=owner_profile_id, owner_member_id=owner_member_id
            )

        node_id = str(args.get("node_id") or "").strip() or None
        clue_id = str(args.get("clue_id") or "").strip() or None
        if item_type == "key_item" and not (node_id or clue_id):
            raise ValueError("关键道具必须绑定节点或线索")

        effects = args.get("effects") or []
        if not isinstance(effects, list):
            raise ValueError("effects 必须是数组")
        for effect in effects:
            if not isinstance(effect, dict):
                raise ValueError("effects 必须是结构化对象")
            if not effect.get("path") or not effect.get("op"):
                raise ValueError("effect 缺少 path/op")
            if "value" not in effect and "value_expr" not in effect:
                raise ValueError("effect 缺少 value/value_expr")
        if item_type == "key_item" and effects:
            raise ValueError("关键道具不能带属性")

        uses_remaining = None if item_type == "key_item" else int(args.get("uses") or 1)
        if uses_remaining is not None and uses_remaining < 1:
            raise ValueError("uses 必须 >= 1")

        item = self.repo.create_item(
            ctx.session,
            ctx.room,
            owner_profile_id=owner_profile_id,
            owner_member_id=owner_member_id,
            container=container,
            item_type=item_type,
            name=name[:80],
            description=str(args.get("description") or "")[:300],
            uses_remaining=uses_remaining,
            effects=effects,
            visibility=self._item_record_visibility(
                ctx,
                container=container,
                owner_profile_id=owner_profile_id,
                owner_member_id=owner_member_id,
                item_type=item_type,
            ),
            node_id=node_id,
            clue_id=clue_id,
            source_type=str(args.get("source_type") or "grant"),
            source_id=str(args.get("source_id") or ""),
        )
        item_dict = self.repo.item_to_dict(item)
        visibility = self._item_event_visibility(
            container,
            owner_profile_id=owner_profile_id,
            owner_member_id=owner_member_id,
            ctx_visibility=ctx.visibility or "table",
        )
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.created",
            "table",
            visibility,
            "system" if args.get("source_type") == "engine" else "ai",
            None,
            {"item": item_dict, "source": "grant", "turn_id": ctx.turn_id},
            canon=True,
        )
        return {"item": item_dict}

    def _handle_use_item(self, ctx: GameContext, args: dict) -> dict:
        """双击使用道具：校验归属/次数 → 应用效果 → 扣次数 → 写事件。"""
        item_id = int(args.get("item_id") or 0)
        item = self.repo.get_item(ctx.session, ctx.room.id, item_id)
        if item is None or item.status != "active":
            raise ValueError("道具不存在或已失效")

        profile_id = ctx.member.profile_id
        if item.container == "personal":
            owned_by_profile = (
                profile_id is not None
                and item.owner_profile_id is not None
                and item.owner_profile_id == profile_id
            )
            owned_by_member = (
                item.owner_member_id is not None
                and item.owner_member_id == ctx.member.id
            )
            if not (owned_by_profile or owned_by_member):
                raise ValueError("这不是你的道具")
        elif item.container != "public":
            raise ValueError(f"未知道具容器：{item.container}")
        else:
            if (
                str(item.visibility or "").startswith("player:")
                and item.visibility != f"player:{profile_id}"
            ):
                raise ValueError("你还没有发现这件公共道具")
            if str(item.visibility or "").startswith("scene:"):
                membership = dict(
                    ((ctx.room.state_json or {}).get("scene_membership") or {})
                )
                own_scene = membership.get(str(profile_id))
                if not own_scene or item.visibility != f"scene:{own_scene}":
                    raise ValueError("你还没有发现这件公共道具")
            state = self._scene_state(ctx)
            if not public_item_visible(state, item.node_id, profile_id, item.clue_id):
                raise ValueError("你还没有发现这件公共道具")

        if item.uses_remaining is not None and int(item.uses_remaining) <= 0:
            raise ValueError("道具已用完")

        effects = list(item.effects_json or [])
        effect_result: dict | None = None
        if effects:
            proposal = proposal_from_payload(
                {
                    "source_type": "item_use",
                    "source_id": f"item:{item.id}",
                    "target_type": "character",
                    "target_id": str(profile_id or ""),
                    "changes": effects,
                },
                proposal_id=new_proposal_id(),
                turn_id=ctx.turn_id,
            )
            effect_result = self.effects.propose_and_apply(
                ctx.session,
                ctx.room,
                ctx.room_character,
                proposal,
                ctx.ruleset,
            )
            if effect_result.get("rejected"):
                first = effect_result["rejected"][0]
                raise ValueError(first.get("reason", "道具效果被拒绝"))

        uses_before = item.uses_remaining
        uses_after = None if uses_before is None else max(0, int(uses_before) - 1)
        status = "consumed" if uses_after == 0 else item.status
        item = self.repo.update_item(
            ctx.session,
            item,
            uses_remaining=uses_after,
            status=status,
        )
        item_dict = self.repo.item_to_dict(item)
        visibility = (
            "table"
            if item.container == "public"
            else (
                f"player:{item.owner_profile_id}"
                if item.owner_profile_id
                else f"member:{item.owner_member_id}"
            )
        )
        payload = {
            "item_id": item.id,
            "item_name": item.name,
            "container": item.container,
            "used_by_profile_id": profile_id,
            "uses_before": uses_before,
            "uses_after": uses_after,
            "effects": effects,
            "effect_applied": (effect_result or {}).get("applied") or [],
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.used",
            "table",
            visibility,
            "player" if profile_id else "system",
            None,
            payload,
            canon=True,
        )
        if uses_after == 0:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "item.consumed",
                "table",
                visibility,
                "player" if profile_id else "system",
                None,
                {"item_id": item.id, "item_name": item.name},
                canon=True,
            )
        return {"item": item_dict, "effect": effect_result}

    def _handle_share_item(self, ctx: GameContext, args: dict) -> dict:
        """把个人道具公开到公共背包：同一实体只改标签，不复制。"""
        item_id = int(args.get("item_id") or 0)
        item = self.repo.get_item(ctx.session, ctx.room.id, item_id)
        if item is None or item.status != "active":
            raise ValueError("道具不存在或已失效")
        if item.container == "public":
            return {"status": "already", "item": self.repo.item_to_dict(item)}
        if item.container != "personal":
            raise ValueError(f"未知道具容器：{item.container}")
        profile_id = ctx.member.profile_id
        owned_by_profile = (
            profile_id is not None
            and item.owner_profile_id is not None
            and item.owner_profile_id == profile_id
        )
        owned_by_member = (
            item.owner_member_id is not None and item.owner_member_id == ctx.member.id
        )
        if not (owned_by_profile or owned_by_member):
            raise ValueError("这不是你的道具")
        item = self.repo.update_item(
            ctx.session,
            item,
            container="public",
            owner_profile_id=None,
            owner_member_id=None,
            visibility="table",
        )
        item_dict = self.repo.item_to_dict(item)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.shared",
            "table",
            "table",
            "player",
            ctx.member.id,
            {
                "item": item_dict,
                "from_container": "personal",
                "to_container": "public",
            },
            canon=True,
        )
        return {"status": "shared", "item": item_dict}

    def _append_item_a2a(
        self, ctx: GameContext, event_type: str, payload: dict
    ) -> None:
        self.repo.append_event(
            ctx.session,
            ctx.room,
            event_type,
            "system",
            "dm",
            "system",
            None,
            payload,
            canon=False,
        )

