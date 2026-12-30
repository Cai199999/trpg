"""动态分支、故事链路生成与节点分支资格校验等分支类工具插件。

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

def _build_chain_quality_report(**kwargs):
    """延迟读取 registry 上的质量报告函数，兼容测试/运行期替换。"""
    from app.tools import registry as registry_module

    fn = getattr(
        registry_module,
        "build_chain_quality_report",
        build_chain_quality_report,
    )
    return fn(**kwargs)


class BranchingToolPlugin:
    """动态分支、故事链路生成与节点分支资格校验等分支类工具插件。"""

    plugin_id = "branching"
    handler_keys = ('propose_story_chain',)
    handler_methods = (
        '_hidden_character_terms',
        '_validate_chain_candidate',
        '_prevalidate_new_mainline_ending',
        '_apply_branch_facts',
        '_continue_fork_direction',
        '_materialize_dynamic_branch',
        '_handle_propose_story_chain',
    )

    def _hidden_character_terms(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> list[str]:
        """收集当前不可见角色信息原文，用于新链/新走向文本的泄漏检查。"""
        try:
            play_mode = room_play_mode({"play_mode": state.get("play_mode")})
            terms: list[str] = []
            for member in self.repo.list_members(ctx.session, ctx.room.id):
                if str(getattr(member, "role", "") or "") == "gm":
                    continue
                room_character = self.repo.get_room_character_for_member(
                    ctx.session, ctx.room.id, member.id
                )
                if room_character is None:
                    continue
                sheet = active_sheet(room_character)
                terms.extend(
                    character_hidden_terms(
                        sheet,
                        play_mode=play_mode,
                        story_injection=getattr(
                            room_character, "story_injection", ""
                        ),
                    )
                )
            return terms[:20]
        except Exception:  # noqa: BLE001 - 泄漏检查辅助失败不阻断主流程
            return []

    def _validate_chain_candidate(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        *,
        nodes: list[dict[str, Any]] | None = None,
        new_clues: list[dict[str, Any]] | None = None,
        ending: dict[str, Any] | None = None,
        chain_id: str = "",
        stage: str = "generation",
        require_hook_contract: bool = False,
        hook_declarations: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        play_mode = room_play_mode(ctx.room)
        hook_ledger = None
        if require_hook_contract:
            from app.application.story_chain_quality_service import (
                build_character_hook_ledger,
            )

            character_sheets = []
            try:
                from app.infrastructure.db.models import RoomCharacter

                rows = ctx.session.scalars(
                    select(RoomCharacter).where(RoomCharacter.room_id == ctx.room.id)
                ).all()
                character_sheets = [dict(row.state_json or {}) for row in rows]
            except Exception:  # noqa: BLE001
                character_sheets = []
            hook_ledger = build_character_hook_ledger(
                ctx.run_sheet,
                state,
                character_sheets=character_sheets,
            )
        candidate = evaluate_chain_generation_candidate(
            play_mode=play_mode,
            run_sheet=ctx.run_sheet,
            state=state,
            nodes=nodes,
            new_clues=new_clues,
            ending=ending,
            hidden_character_terms=self._hidden_character_terms(ctx, state),
            hook_ledger=hook_ledger,
            hook_declarations=(
                hook_declarations
                if isinstance(hook_declarations, dict)
                else (
                    state.get("pending_hook_declarations")
                    if isinstance(state.get("pending_hook_declarations"), dict)
                    else None
                )
            ),
            require_hook_contract=require_hook_contract,
        )
        candidate["stage"] = stage
        if not candidate.get("passed"):
            try:
                from app.application.story_chain_eval_platform import (
                    record_evaluation,
                )

                record_evaluation(
                    ctx.session,
                    room_id=getattr(ctx.room, "id", None),
                    chain_id=chain_id,
                    report={
                        "schema_version": "story_chain_evaluation.v1",
                        "stage": stage,
                        "experiment": (
                            state.get("quality_experiment")
                            if isinstance(state.get("quality_experiment"), dict)
                            else {}
                        ),
                        "evaluated_at": __import__("datetime")
                        .datetime.now(__import__("datetime").timezone.utc)
                        .isoformat(timespec="seconds"),
                        "chain_id": chain_id,
                        "mode": "",
                        "play_mode": play_mode,
                        "role_visibility_policy": character_visibility_policy(
                            play_mode
                        ),
                        "passed": False,
                        "score": None,
                        "hard_gate_failed": list(
                            candidate.get("failed_codes") or []
                        ),
                        "issues": list(candidate.get("issues") or []),
                        "llm": {},
                        "branch_eval_schema": "",
                        "rubric_version": "",
                    },
                    mode="",
                    play_mode=play_mode,
                    role_visibility_policy=character_visibility_policy(
                        play_mode
                    ),
                    source="runtime_generation",
                )
            except Exception:  # noqa: BLE001 - 评测入库失败不阻断拒绝
                pass
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "story.chain.quality_failed",
                "dm",
                "dm",
                "system",
                None,
                {
                    "chain_id": chain_id,
                    "stage": stage,
                    "failed_codes": list(candidate.get("failed_codes") or []),
                    "turn_id": ctx.turn_id,
                },
                canon=False,
            )
            raise ValueError(
                "故事链路质量审查未通过："
                + "、".join(candidate.get("failed_codes") or ["unknown"])
            )
        return candidate

    def _prevalidate_new_mainline_ending(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        ending: dict[str, Any],
    ) -> dict[str, Any]:
        """新链结局落库前的硬门禁预校验；失败明确拒绝并记录评测。"""
        from app.domain.session_overlay import effective_run_sheet

        branch_active = active_branch(state)
        if branch_active is None:
            return {"passed": True, "hard_gate_failed": [], "issues": []}
        ending_id = str(ending.get("id") or "")
        planned_state = copy.deepcopy(state)
        planned_state["ending_id"] = ending_id
        record_generated_ending(planned_state, ending)
        planned_record = copy.deepcopy(branch_active)
        planned_record["status"] = "ended"
        planned_record["mode"] = BRANCH_MODE_ENDING
        planned_record["ending_id"] = ending_id
        planned_record["summary"] = str(ending.get("summary") or "")
        base_sheet = ctx.room.run_sheet_json or {}
        effective_after = effective_run_sheet(base_sheet, planned_state)
        node_ids = set(
            str(item) for item in (branch_active.get("node_ids") or [])
        )
        nodes = [
            item
            for item in (effective_after.get("key_nodes") or [])
            if isinstance(item, dict) and str(item.get("id") or "") in node_ids
        ]
        pre_state = (
            branch_active.get("pre_fork_state")
            if isinstance(branch_active.get("pre_fork_state"), dict)
            else {}
        )
        pre_values = (
            pre_state.get("values")
            if isinstance(pre_state.get("values"), dict)
            else {}
        )
        events = list(self.repo.list_events(ctx.session, ctx.room.id))
        events.append(
            {
                "type": "story.branch.exited",
                "branch_id": str(branch_active.get("branch_id") or ""),
                "ending_id": ending_id,
            }
        )
        report = _build_chain_quality_report(
            mode=BRANCH_MODE_ENDING,
            play_mode=room_play_mode(ctx.room),
            base_sheet=base_sheet,
            after_sheet=effective_after,
            before_state={
                "clues": pre_values.get("clues") or [],
                "resolved_nodes": pre_values.get("resolved_nodes") or [],
                "ending_id": pre_values.get("ending_id") or "",
                "current_node_id": pre_values.get("current_node_id") or "",
            },
            after_state={
                "clues": list(planned_state.get("clues") or []),
                "resolved_nodes": list(
                    planned_state.get("resolved_nodes") or []
                ),
                "ending_id": ending_id,
                "current_node_id": str(
                    planned_state.get("current_node_id") or ""
                ),
            },
            branch_record=planned_record,
            nodes=nodes,
            events=events,
            branch_facts=branch_active.get("branch_facts") or [],
            hidden_character_terms=self._hidden_character_terms(ctx, state),
            experiment=(
                state.get("quality_experiment")
                if isinstance(state.get("quality_experiment"), dict)
                else None
            ),
            use_llm=False,
        )
        report["stage"] = "pre_ending"
        experiment_policy = story_chain_policy(
            {
                **state,
                "story_source": state.get("story_source")
                or getattr(ctx.room, "story_source", ""),
            }
        )
        if (
            experiment_policy.get("roleplay_experiment_enabled")
            and experiment_policy.get("play_mode") == "roleplay"
        ):
            from app.application.story_chain_quality_service import (
                build_character_hook_ledger,
                evaluate_hook_consistency,
            )

            character_sheets: list[dict[str, Any]] = []
            try:
                from app.infrastructure.db.models import RoomCharacter

                rows = ctx.session.scalars(
                    select(RoomCharacter).where(
                        RoomCharacter.room_id == ctx.room.id
                    )
                ).all()
                character_sheets = [dict(row.state_json or {}) for row in rows]
            except Exception:  # noqa: BLE001
                character_sheets = []
            ledger = build_character_hook_ledger(
                ctx.run_sheet, state, character_sheets=character_sheets
            )
            hook_report = evaluate_hook_consistency(
                ledger,
                declarations=(
                    ending.get("hook_declarations")
                    if isinstance(ending.get("hook_declarations"), dict)
                    else (
                        state.get("pending_hook_declarations")
                        if isinstance(state.get("pending_hook_declarations"), dict)
                        else None
                    )
                ),
                nodes=nodes,
                ending=ending,
            )
            if not hook_report.get("passed"):
                report["hook_consistency"] = hook_report
                report["issues"] = [
                    *(report.get("issues") or []),
                    *(hook_report.get("issues") or []),
                ]
                report["hard_gate_failed"] = list(
                    dict.fromkeys(
                        [
                            *(report.get("hard_gate_failed") or []),
                            *(hook_report.get("failed_codes") or []),
                        ]
                    )
                )
                report["passed"] = False
        if not report.get("passed"):
            chain_id = str(branch_active.get("chain_id") or "")
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "story.chain.quality_failed",
                "dm",
                "dm",
                "system",
                None,
                {
                    "chain_id": chain_id,
                    "stage": "pre_ending",
                    "failed_codes": list(
                        report.get("hard_gate_failed") or []
                    ),
                    "turn_id": ctx.turn_id,
                },
                canon=False,
            )
            try:
                from app.application.story_chain_eval_platform import (
                    record_evaluation,
                )

                record_evaluation(
                    ctx.session,
                    room_id=getattr(ctx.room, "id", None),
                    chain_id=chain_id,
                    report=report,
                    parent_chain_id=str(
                        (
                            get_chain(state, chain_id) or {}
                        ).get("parent_chain_id")
                        or ""
                    ),
                    depth=int(
                        (get_chain(state, chain_id) or {}).get("depth") or 0
                    ),
                    mode=BRANCH_MODE_ENDING,
                    play_mode=room_play_mode(ctx.room),
                    role_visibility_policy=str(
                        (get_chain(state, chain_id) or {}).get(
                            "role_visibility_policy"
                        )
                        or ""
                    ),
                    source="runtime_precheck",
                )
            except Exception:  # noqa: BLE001
                pass
            raise ValueError(
                "新走向结局未通过质量门禁："
                + "、".join(report.get("hard_gate_failed") or ["unknown"])
            )
        return report

    def _apply_branch_facts(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        proposals: list[dict[str, Any]] | None,
        *,
        branch_id: str,
        source_node_id: str,
        branch_node_ids: list[str],
    ) -> list[dict[str, Any]]:
        """服务端校验并写入受控分支事实/线索/证物（带 origin=branch 授权）。"""
        if not proposals:
            return []
        accepted, rejected = authorize_branch_facts(
            proposals,
            branch_id=branch_id,
            source_node_id=source_node_id,
            branch_node_ids=branch_node_ids,
            run_sheet=ctx.run_sheet,
            state=state,
        )
        overlay = ensure_overlay(state)
        overlay_clues = [
            copy.deepcopy(item)
            for item in (overlay.get("clues") or [])
            if isinstance(item, dict)
        ]
        overlay_facts = [
            copy.deepcopy(item)
            for item in (overlay.get("branch_facts") or [])
            if isinstance(item, dict)
        ]
        run_clues = ctx.run_sheet.get("clues")
        if not isinstance(run_clues, list):
            run_clues = []
            ctx.run_sheet["clues"] = run_clues
        for fact in accepted:
            clue_entry = {
                "id": fact["id"],
                "title": fact.get("title") or fact["text"][:24],
                "text": fact["text"],
                "node_id": source_node_id,
                "tier": "core",
                "kind": fact.get("kind") or "clue",
                "origin": "branch",
                "branch_id": branch_id,
                "source_node_id": source_node_id,
                "visibility": "public",
            }
            if not any(
                isinstance(item, dict)
                and str(item.get("id") or "") == clue_entry["id"]
                for item in overlay_clues
            ):
                overlay_clues.append(copy.deepcopy(clue_entry))
            if not any(
                isinstance(item, dict)
                and str(item.get("id") or "") == clue_entry["id"]
                for item in run_clues
            ):
                run_clues.append(copy.deepcopy(clue_entry))
            if not any(
                isinstance(item, dict)
                and str(item.get("id") or "") == fact["id"]
                for item in overlay_facts
            ):
                overlay_facts.append(copy.deepcopy(fact))
            record_branch_fact(state, fact)
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "story.branch.fact.authorized",
                "dm",
                "dm",
                "system",
                None,
                {
                    "branch_id": branch_id,
                    "fact_id": fact["id"],
                    "kind": fact.get("kind") or "clue",
                    "title": fact.get("title") or "",
                    "source_node_id": source_node_id,
                    "origin": "branch",
                    "turn_id": ctx.turn_id,
                },
                canon=True,
            )
        overlay["clues"] = overlay_clues
        overlay["branch_facts"] = overlay_facts
        for item in rejected:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "story.branch.fact.rejected",
                "dm",
                "dm",
                "system",
                None,
                {
                    "branch_id": branch_id,
                    "reason": str(item.get("reason") or "unauthorized"),
                    "title": str(item.get("title") or "")[:60],
                    "source_node_id": source_node_id,
                    "turn_id": ctx.turn_id,
                },
                canon=False,
            )
        return accepted

    def _continue_fork_direction(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        node: dict[str, Any],
        node_id: str,
        action: str,
        branch_active: dict[str, Any],
        *,
        force_ending: bool = False,
    ) -> dict[str, Any]:
        """新走向按需续写下一段节点，或在收束/上限时生成新的 generated 结局。"""
        branch_id = str(branch_active.get("branch_id") or "")
        anchor_node_id = str(branch_active.get("anchor_node_id") or node_id)
        turns = int(branch_active.get("turns") or 0)
        max_turns = max(1, int(branch_active.get("max_turns") or 1))
        max_nodes = max(1, int(branch_active.get("max_nodes") or 1))
        branch_node_ids = [str(item) for item in (branch_active.get("node_ids") or [])]
        max_tokens = max(
            0, int(settings.story_dynamic_branch_fork_token_budget or 0)
        )
        tokens_used = int(branch_active.get("tokens_used") or 0)
        hit_limit = (
            turns >= max_turns
            or len(branch_node_ids) >= max_nodes
            or (max_tokens > 0 and tokens_used >= max_tokens)
        )
        mode = BRANCH_MODE_ENDING if (force_ending or hit_limit) else "continue"
        if mode == BRANCH_MODE_ENDING:
            branch_active["mode"] = BRANCH_MODE_ENDING
            branch_active["role"] = branch_role_for_mode(BRANCH_MODE_ENDING)
        step_nodes = (
            0
            if mode == BRANCH_MODE_ENDING
            else max(
                1,
                min(
                    int(settings.story_dynamic_branch_fork_step_nodes or 1),
                    max_nodes - len(branch_node_ids),
                ),
            )
        )
        branch_titles: list[str] = []
        branch_nodes_by_id = {
            str(item.get("id") or ""): item
            for item in (ctx.run_sheet.get("key_nodes") or [])
            if isinstance(item, dict) and item.get("id")
        }
        existing_nodes: list[dict[str, Any]] = []
        for item in branch_active.get("node_ids") or []:
            branch_node = branch_nodes_by_id.get(str(item))
            if isinstance(branch_node, dict):
                existing_nodes.append(
                    {
                        "title": branch_node.get("title") or "",
                        "summary": branch_node.get("summary") or "",
                    }
                )
        try:
            plan = DynamicBranchService().plan_branch(
                run_sheet=ctx.run_sheet,
                state=state,
                current_node=node,
                player_action=action,
                anchor_node_id=anchor_node_id,
                return_to="",
                branch_id=branch_id,
                depth=int(branch_active.get("depth") or 1),
                max_nodes=step_nodes or 1,
                room_id=getattr(ctx.room, "id", None),
                room_title=str(getattr(ctx.room, "title", "") or ""),
                proposal_hint=None,
                branch_mode=mode,
                continuation=int(branch_active.get("continuations") or 0) + 1,
                existing_nodes=existing_nodes,
                branch_facts=list(branch_active.get("branch_facts") or []),
                archived_path=list(branch_active.get("archived_path") or []),
                can_end=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"新走向续写失败：{str(exc)[:160]}") from exc
        usage = plan.get("usage") if isinstance(plan.get("usage"), dict) else {}
        plan_tokens = int(
            usage.get("total_tokens")
            or (
                int(usage.get("prompt_tokens") or 0)
                + int(usage.get("completion_tokens") or 0)
            )
        )
        plan_nodes = list(plan.get("nodes") or []) if mode != BRANCH_MODE_ENDING else []
        ending_proposal = plan.get("ending") if isinstance(plan.get("ending"), dict) else None
        if mode == BRANCH_MODE_ENDING and not ending_proposal:
            raise ValueError("新走向收束失败：分支 Agent 未返回有效结局")
        chain_id = str(branch_active.get("chain_id") or "")
        if plan_nodes:
            self._validate_chain_candidate(
                ctx,
                state,
                nodes=plan_nodes[:step_nodes],
                new_clues=plan.get("new_clues")
                if isinstance(plan.get("new_clues"), list)
                else [],
                chain_id=chain_id,
                stage="continue",
            )
        if ending_proposal:
            self._validate_chain_candidate(
                ctx,
                state,
                ending=ending_proposal,
                chain_id=chain_id,
                stage="ending",
            )
        if plan_nodes:
            dynamic_sheet = copy.deepcopy(ctx.run_sheet)
            source_node = next(
                (
                    item
                    for item in dynamic_sheet.get("key_nodes", [])
                    if isinstance(item, dict) and item.get("id") == node_id
                ),
                None,
            )
            materialized = (
                materialize_branch_nodes(
                    dynamic_sheet,
                    source_node,
                    None,
                    plan_nodes[:step_nodes],
                    branch_id=branch_id,
                    anchor_node_id=anchor_node_id,
                    return_to="",
                    turn_id=ctx.turn_id,
                    max_nodes=step_nodes,
                    depth=int(branch_active.get("depth") or 1),
                    branch_mode=BRANCH_MODE_FORK,
                    continuation_index=len(branch_node_ids),
                )
                if isinstance(source_node, dict)
                else None
            )
            if materialized is not None:
                ctx.run_sheet = dynamic_sheet
                new_nodes = list(materialized.get("nodes") or [])
                node_by_id = {str(item.get("id") or ""): item for item in new_nodes}
                new_ids = list(node_by_id)
                for edge in materialized.get("edge_links") or []:
                    target_node = node_by_id.get(str(edge.get("to") or ""))
                    if target_node is None:
                        continue
                    record_runtime_node(
                        state,
                        kind="dynamic",
                        node=target_node,
                        source_id=str(edge.get("from") or ""),
                        link=dict(edge.get("link") or {}),
                    )
                created = list(state.get("dynamic_nodes_created") or [])
                created.extend(new_ids)
                state["dynamic_nodes_created"] = created[-20:]
                extend_branch_nodes(
                    state,
                    node_ids=new_ids,
                    node_titles=[str(item.get("title") or "") for item in new_nodes],
                    tokens_used=plan_tokens,
                )
                accepted_facts = self._apply_branch_facts(
                    ctx,
                    state,
                    plan.get("new_clues") if isinstance(plan.get("new_clues"), list) else [],
                    branch_id=branch_id,
                    source_node_id=new_ids[0],
                    branch_node_ids=[
                        *(branch_active.get("node_ids") or []),
                        *new_ids,
                    ],
                )
                if chain_id:
                    append_chain_nodes(
                        state,
                        chain_id,
                        node_ids=new_ids,
                        node_titles=[
                            str(item.get("title") or "") for item in new_nodes
                        ],
                        facts=accepted_facts,
                        tokens_used=plan_tokens,
                    )
                for order, item in enumerate(new_nodes, start=1):
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "story.node.generated",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "node_id": item.get("id"),
                            "source_node_id": (
                                node_id
                                if order == 1
                                else new_nodes[order - 2].get("id")
                            ),
                            "target_node_id": (
                                (item.get("links") or [{}])[0].get("to") or ""
                            ),
                            "title": item.get("title"),
                            "summary": item.get("summary"),
                            "branch_id": branch_id,
                            "branch_mode": BRANCH_MODE_FORK,
                            "role": branch_role_for_mode(BRANCH_MODE_FORK),
                            "branch_order": len(branch_node_ids) + order,
                            "proposed_by": str(plan.get("source") or "branch_agent"),
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
                return {
                    "next": new_ids[0],
                    "nodes": new_nodes,
                    "ending": None,
                    "tokens": plan_tokens,
                    "mode": BRANCH_MODE_FORK,
                }
        if ending_proposal:
            branch_active["mode"] = BRANCH_MODE_ENDING
            branch_active["role"] = branch_role_for_mode(BRANCH_MODE_ENDING)
            return {
                "next": "",
                "nodes": [],
                "ending": ending_proposal,
                "tokens": plan_tokens,
                "mode": BRANCH_MODE_ENDING,
            }
        return {
            "next": "",
            "nodes": [],
            "ending": None,
            "tokens": plan_tokens,
            "mode": BRANCH_MODE_FORK,
        }

    def _materialize_dynamic_branch(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        node: dict[str, Any],
        node_id: str,
        action: str,
        dynamic_proposal: dict[str, Any],
        original_link: dict[str, Any] | None,
        *,
        branch_mode: str = BRANCH_MODE_RETURN,
        force_new_branch: bool = False,
        existing_chain_id: str = "",
        temp_state_snapshot_override: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """物化一次动态分支（分支 Agent 生成节点序列或单节点兜底），返回首个节点信息。"""
        result_payload: dict[str, Any] | None = None
        # 运行期受控动态分支：分支 Agent 按上下文生成 1..N 个节点；
        # return 模式主线挂起、分支结束回到 return_to；
        # fork/ending 新走向（P4）成为新的当前主线方向，原主线未走节点归档；
        # force_new_branch 允许在新走向节点上嵌套开启子链（挂起父分支）。
        current_active = active_branch(state)
        parent_branch = (
            current_active if (force_new_branch and current_active) else None
        )
        effective_active = None if parent_branch else current_active
        source_is_branch = is_dynamic_node(node)
        source_depth = int(((node.get("dynamic") or {}).get("branch_depth") or 0))
        branch_depth = (source_depth + 1) if current_active else 1
        is_nested_new_chain = bool(parent_branch)
        mode = (
            normalize_branch_mode(branch_mode)
            if (not current_active or is_nested_new_chain)
            else normalize_branch_mode(current_active.get("mode"))
        )
        is_new_mainline = mode in NEW_MAINLINE_MODES
        policy = story_chain_policy(
            {
                **state,
                "story_source": state.get("story_source")
                or getattr(ctx.room, "story_source", ""),
            }
        )
        if is_new_mainline and not policy.get("story_chain_allowed"):
            code = str(policy.get("story_chain_disabled_code") or "")
            reason = str(policy.get("story_chain_disabled_reason") or "")
            raise ValueError(f"{code}: {reason}" if code else reason)
        if mode == BRANCH_MODE_RETURN and not policy.get("temporary_branch_enabled"):
            raise ValueError(
                "TEMPORARY_BRANCH_DISABLED: 当前房间设置未开启临时发散分支"
            )
        require_roleplay_hook_contract = bool(
            is_new_mainline
            and policy.get("roleplay_experiment_enabled")
            and policy.get("play_mode") == "roleplay"
        )
        max_depth = max(1, int(settings.story_dynamic_branch_max_depth or 1))
        existing_dynamic_count = len(
            [
                item
                for item in (ctx.run_sheet.get("key_nodes") or [])
                if isinstance(item, dict) and is_dynamic_node(item)
            ]
        )
        if is_new_mainline:
            remaining_total = max(
                0,
                int(settings.story_dynamic_branch_fork_max_nodes or 12)
                - existing_dynamic_count,
            )
        else:
            remaining_total = max(
                0, int(settings.story_dynamic_node_max or 0) - existing_dynamic_count
            )
        max_rooms = max(0, int(settings.story_dynamic_branch_max_rooms or 0))
        token_budget = int(
            (
                settings.story_dynamic_branch_fork_token_budget
                if is_new_mainline
                else settings.story_dynamic_branch_token_budget
            )
            or 0
        )
        rejection_reason = ""
        if is_new_mainline:
            if remaining_total <= 0:
                rejection_reason = "invalid_or_limit"
        elif int(settings.story_dynamic_node_max or 0) >= 0 and remaining_total <= 0:
            rejection_reason = "invalid_or_limit"
        if not rejection_reason and not is_new_mainline and source_is_branch and current_active and branch_depth > max_depth:
            rejection_reason = "branch_depth_limit"
        if (
            not rejection_reason
            and (not current_active or force_new_branch)
            and branch_room_count(state) >= max_rooms
        ):
            rejection_reason = "branch_room_limit"
        if (
            not rejection_reason
            and effective_active
            and token_budget > 0
            and int(effective_active.get("tokens_used") or 0) >= token_budget
        ):
            rejection_reason = "branch_token_budget_limit"
        if not rejection_reason:
            return_target = str((original_link or {}).get("to") or "") or node_id
            return_node = next(
                (
                    item
                    for item in (ctx.run_sheet.get("key_nodes") or [])
                    if isinstance(item, dict)
                    and str(item.get("id") or "") == return_target
                ),
                None,
            )
            archived_path: list[dict[str, Any]] = []
            parent_chain_id = ""
            parent_chain_record: dict[str, Any] | None = None
            if is_nested_new_chain and parent_branch is not None:
                parent_chain_id = str(parent_branch.get("chain_id") or "")
                parent_chain_record = (
                    get_chain(state, parent_chain_id) if parent_chain_id else None
                )
                if parent_chain_record is None:
                    from app.domain.story_chain import root_chain

                    parent_chain_record = root_chain(state)
                    parent_chain_id = str(
                        (parent_chain_record or {}).get("chain_id") or ""
                    )
                parent_nodes_by_id = {
                    str(item.get("id") or ""): item
                    for item in (ctx.run_sheet.get("key_nodes") or [])
                    if isinstance(item, dict) and item.get("id")
                }
                parent_ids = [
                    str(item) for item in (parent_branch.get("node_ids") or [])
                ]
                try:
                    current_index = parent_ids.index(str(node_id))
                except ValueError:
                    current_index = -1
                remaining_ids = (
                    parent_ids[current_index + 1 :]
                    if current_index >= 0
                    else parent_ids
                )
                for parent_node_id in remaining_ids:
                    parent_node = parent_nodes_by_id.get(parent_node_id) or {}
                    archived_path.append(
                        {
                            "id": parent_node_id,
                            "title": str(parent_node.get("title") or ""),
                            "summary": str(parent_node.get("summary") or "")[:200],
                            "kind": str(parent_node.get("kind") or "dynamic"),
                            "links": [],
                        }
                    )
                return_target = str(parent_branch.get("return_to") or node_id)
                branch_original_link = None
            elif is_new_mainline:
                archived_path = archive_mainline_path(
                    ctx.run_sheet,
                    node_id,
                    return_target if return_target != node_id else "",
                )
                branch_original_link = None
            elif return_node is None or is_dynamic_node(return_node):
                return_target = node_id
                branch_original_link = None
            else:
                branch_original_link = original_link
            if is_new_mainline:
                max_plan_nodes = max(
                    1,
                    min(
                        int(settings.story_dynamic_branch_max_nodes or 1),
                        int(settings.story_dynamic_branch_fork_max_nodes or 12),
                        remaining_total or 1,
                    ),
                )
            else:
                max_plan_nodes = max(
                    1,
                    min(
                        int(settings.story_dynamic_branch_max_nodes or 1),
                        int(settings.story_dynamic_branch_max_turns or 1),
                        remaining_total or 1,
                    ),
                )
            branch_id = (
                str(current_active.get("branch_id"))
                if current_active and not force_new_branch
                else allocate_branch_id(state, node_id)
            )
            anchor_node_id = (
                str(current_active.get("anchor_node_id") or node_id)
                if current_active and not force_new_branch
                else node_id
            )
            play_mode = room_play_mode(ctx.room)
            chain_id = ""
            depth_limit = max(1, int(settings.story_chain_max_depth or 4))
            max_chains = max(1, int(settings.story_chain_max_chains or 24))
            if parent_chain_record is None:
                from app.domain.story_chain import root_chain

                parent_chain_record = root_chain(state)
                parent_chain_id = str(
                    (parent_chain_record or {}).get("chain_id") or ""
                )
            parent_depth = int((parent_chain_record or {}).get("depth") or 0)
            is_new_branch_creation = (not current_active) or (
                is_new_mainline and is_nested_new_chain
            )
            if is_new_branch_creation and is_new_mainline and not existing_chain_id:
                if not story_chain_enabled(
                    {
                        **state,
                        "story_source": state.get("story_source")
                        or getattr(ctx.room, "story_source", ""),
                    }
                ):
                    raise ValueError(
                        "当前房间设置未开启新故事链路生成，可在房间设置中开启"
                    )
                chain_count = len(
                    (((state.get("story_chains") or {}).get("chains")) or {})
                )
                if parent_depth + 1 > depth_limit or chain_count >= max_chains:
                    raise ValueError("故事链路嵌套深度或数量已达上限")
            if is_new_branch_creation and is_nested_new_chain:
                suspend_active_branch(state)
                if parent_chain_id:
                    update_chain(state, parent_chain_id, status="suspended")
            if existing_chain_id:
                chain_record = get_chain(state, existing_chain_id)
                if chain_record is None:
                    raise ValueError("待生成的故事链路不存在")
                chain_id = existing_chain_id
                is_nested_new_chain = bool(force_new_branch)
                trigger = (
                    chain_record.get("trigger")
                    if isinstance(chain_record.get("trigger"), dict)
                    else {}
                )
                create_child_chain_result = None
            elif is_new_branch_creation:
                trigger = {
                    "reason": (
                        "nested_fork"
                        if is_nested_new_chain
                        else ("fork" if is_new_mainline else "offpath_return")
                    ),
                    "player_action": str(action or "")[:200],
                    "turn_id": ctx.turn_id,
                    "anchor_node_id": node_id,
                }
                create_child_chain_result = create_child_chain(
                    state,
                    parent_chain_id=parent_chain_id,
                    mode=(
                        CHAIN_MODE_PERSISTENT
                        if is_new_mainline
                        else CHAIN_MODE_TEMP
                    ),
                    play_mode=play_mode,
                    summary=action,
                    trigger=trigger,
                    branch_id=branch_id,
                    archived_path=archived_path,
                    budget={
                        "max_nodes": int(
                            (
                                settings.story_dynamic_branch_fork_max_nodes
                                if is_new_mainline
                                else settings.story_dynamic_branch_max_nodes
                            )
                            or 3
                        ),
                        "max_turns": int(
                            (
                                settings.story_dynamic_branch_fork_max_turns
                                if is_new_mainline
                                else settings.story_dynamic_branch_max_turns
                            )
                            or 5
                        ),
                        "token_budget": token_budget,
                    },
                    max_depth=depth_limit,
                    max_chains=max_chains,
                )
                if create_child_chain_result is None and is_new_mainline:
                    raise ValueError("故事链路数量或深度已达上限")
                chain_id = str((create_child_chain_result or {}).get("chain_id") or "")
            plan_source = "fallback_single_node"
            plan_nodes: list[dict[str, Any]] = []
            plan_new_clues: list[dict[str, Any]] = []
            plan_tokens = 0
            plan_hook_declarations: dict[str, Any] | None = None
            nested_existing_nodes: list[dict[str, Any]] | None = None
            if is_nested_new_chain and parent_branch is not None:
                nested_nodes_by_id = {
                    str(item.get("id") or ""): item
                    for item in (ctx.run_sheet.get("key_nodes") or [])
                    if isinstance(item, dict) and item.get("id")
                }
                nested_existing_nodes = []
                for parent_node_id in parent_branch.get("node_ids") or []:
                    parent_node = nested_nodes_by_id.get(str(parent_node_id))
                    if isinstance(parent_node, dict):
                        nested_existing_nodes.append(
                            {
                                "title": parent_node.get("title") or "",
                                "summary": parent_node.get("summary") or "",
                            }
                        )
            if settings.story_dynamic_branch_enabled:
                try:
                    plan = DynamicBranchService().plan_branch(
                        run_sheet=ctx.run_sheet,
                        state=state,
                        current_node=node,
                        player_action=action,
                        anchor_node_id=anchor_node_id,
                        return_to=return_target,
                        branch_id=branch_id,
                        depth=branch_depth,
                        max_nodes=max_plan_nodes,
                        room_id=getattr(ctx.room, "id", None),
                        room_title=str(getattr(ctx.room, "title", "") or ""),
                        proposal_hint=dynamic_proposal,
                        branch_mode="fork" if is_new_mainline else BRANCH_MODE_RETURN,
                        continuation=0,
                        existing_nodes=nested_existing_nodes,
                        branch_facts=(
                            list(parent_branch.get("branch_facts") or [])
                            if is_nested_new_chain and parent_branch is not None
                            else None
                        ),
                        archived_path=archived_path if is_new_mainline else None,
                        can_end=is_new_mainline,
                    )
                    plan_nodes = list(plan.get("nodes") or [])[:max_plan_nodes]
                    if is_new_mainline:
                        plan_new_clues = list(plan.get("new_clues") or [])
                        raw_decl = plan.get("hook_declarations")
                        if isinstance(raw_decl, dict):
                            plan_hook_declarations = dict(raw_decl)
                    if plan_nodes:
                        plan_source = str(plan.get("source") or "branch_agent")
                        usage = (
                            plan.get("usage")
                            if isinstance(plan.get("usage"), dict)
                            else {}
                        )
                        plan_tokens = int(
                            usage.get("total_tokens")
                            or (
                                int(usage.get("prompt_tokens") or 0)
                                + int(usage.get("completion_tokens") or 0)
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    if is_new_mainline:
                        raise ValueError(
                            f"开启新走向失败：{str(exc)[:160]}"
                        ) from exc
                    plan_nodes = []
            if not plan_nodes and not is_new_mainline:
                fallback_title = str(dynamic_proposal.get("title") or "").strip()[:80]
                fallback_summary = str(dynamic_proposal.get("summary") or "").strip()[:300]
                if fallback_title and fallback_summary:
                    plan_nodes = [
                        {
                            "title": fallback_title,
                            "summary": fallback_summary,
                            "guidance": str(
                                dynamic_proposal.get("guidance") or ""
                            ).strip()[:400]
                            or fallback_summary,
                        }
                    ]
            chain_candidate_report: dict[str, Any] = {}
            if is_new_mainline and plan_nodes:
                chain_candidate_report = self._validate_chain_candidate(
                    ctx,
                    state,
                    nodes=plan_nodes,
                    new_clues=plan_new_clues,
                    chain_id=chain_id,
                    stage="generation",
                    require_hook_contract=require_roleplay_hook_contract,
                    hook_declarations=plan_hook_declarations,
                )
            dynamic_sheet = copy.deepcopy(ctx.run_sheet)
            source_node = next(
                (
                    item
                    for item in dynamic_sheet.get("key_nodes", [])
                    if isinstance(item, dict) and item.get("id") == node_id
                ),
                None,
            )
            materialized = (
                materialize_branch_nodes(
                    dynamic_sheet,
                    source_node,
                    branch_original_link,
                    plan_nodes,
                    branch_id=branch_id,
                    anchor_node_id=anchor_node_id,
                    return_to=return_target,
                    turn_id=ctx.turn_id,
                    max_nodes=max_plan_nodes,
                    depth=branch_depth,
                    branch_mode=mode,
                )
                if isinstance(source_node, dict) and plan_nodes
                else None
            )
            if materialized is not None:
                ctx.run_sheet = dynamic_sheet
                branch_nodes = list(materialized.get("nodes") or [])
                dynamic_node = branch_nodes[0]
                node_by_id = {
                    str(item.get("id") or ""): item for item in branch_nodes
                }
                branch_node_ids = list(node_by_id)
                last_branch_id = str(branch_nodes[-1].get("id") or "")
                for edge in materialized.get("edge_links") or []:
                    target_node = node_by_id.get(str(edge.get("to") or ""))
                    if target_node is None:
                        continue
                    record_runtime_node(
                        state,
                        kind="dynamic",
                        node=target_node,
                        source_id=str(edge.get("from") or ""),
                        link=dict(edge.get("link") or {}),
                    )
                return_edge = next(
                    (
                        edge
                        for edge in (materialized.get("edge_links") or [])
                        if str(edge.get("from") or "") == last_branch_id
                    ),
                    None,
                )
                if return_edge is not None:
                    record_runtime_link(
                        state,
                        last_branch_id,
                        dict(return_edge.get("link") or {}),
                    )
                link = {"to": dynamic_node["id"], "kind": "dynamic"}
                created = list(state.get("dynamic_nodes_created") or [])
                created.extend(item.get("id") for item in branch_nodes)
                state["dynamic_nodes_created"] = created[-20:]
                start_or_extend_branch(
                    state,
                    branch_id=branch_id,
                    anchor_node_id=anchor_node_id,
                    return_to=return_target,
                    source_node_id=node_id,
                    node_ids=branch_node_ids,
                    node_titles=[
                        str(item.get("title") or "") for item in branch_nodes
                    ],
                    player_action=action,
                    depth=branch_depth,
                    max_nodes=int(
                        (
                            settings.story_dynamic_branch_fork_max_nodes
                            if is_new_mainline
                            else settings.story_dynamic_branch_max_nodes
                        )
                        or 3
                    ),
                    max_turns=int(
                        (
                            settings.story_dynamic_branch_fork_max_turns
                            if is_new_mainline
                            else settings.story_dynamic_branch_max_turns
                        )
                        or 5
                    ),
                    tokens_used=plan_tokens,
                    mode=mode,
                    role=branch_role_for_mode(mode),
                    archived_path=archived_path,
                    archived_from_node_id=(
                        return_target
                        if is_new_mainline
                        and archived_path
                        and not is_nested_new_chain
                        else ""
                    ),
                    pre_fork_state=(
                        snapshot_pre_fork_state(state)
                        if is_new_mainline and is_new_branch_creation
                        else None
                    ),
                    temp_state_snapshot=(
                        (
                            temp_state_snapshot_override
                            if isinstance(temp_state_snapshot_override, dict)
                            else snapshot_temp_branch_state(state)
                        )
                        if (not is_new_mainline and is_new_branch_creation)
                        else None
                    ),
                    chain_id=chain_id,
                    parent_branch_id=(
                        str(parent_branch.get("branch_id") or "")
                        if parent_branch is not None
                        else ""
                    ),
                )
                accepted_facts: list[dict[str, Any]] = []
                if is_new_mainline and plan_new_clues:
                    accepted_facts = self._apply_branch_facts(
                        ctx,
                        state,
                        plan_new_clues,
                        branch_id=branch_id,
                        source_node_id=branch_node_ids[0],
                        branch_node_ids=branch_node_ids,
                    )
                if chain_id:
                    append_chain_nodes(
                        state,
                        chain_id,
                        node_ids=branch_node_ids,
                        node_titles=[
                            str(item.get("title") or "") for item in branch_nodes
                        ],
                        facts=accepted_facts,
                        tokens_used=plan_tokens,
                    )
                    update_chain(
                        state,
                        chain_id,
                        status="active",
                        title=str(branch_nodes[0].get("title") or "")[:120],
                        summary=(
                            str(branch_nodes[0].get("summary") or "")[:400]
                            or str(action or "")[:400]
                        ),
                        archived_path=archived_path,
                        branch_id=branch_id,
                        trigger=(
                            {
                                **(get_chain(state, chain_id) or {}).get(
                                    "trigger", {}
                                ),
                                "branch_id": branch_id,
                                "anchor_node_id": anchor_node_id,
                            }
                        ),
                        quality_report=(
                            chain_candidate_report
                            if chain_candidate_report
                            else {"stage": "generation", "passed": True}
                        ),
                    )
                    if not existing_chain_id:
                        self.repo.append_event(
                            ctx.session,
                            ctx.room,
                            "story.chain.created",
                            "dm",
                            "dm",
                            "system",
                            None,
                            {
                                "chain_id": chain_id,
                            "parent_chain_id": parent_chain_id,
                            "depth": parent_depth + 1 if parent_chain_id else 0,
                            "mode": (
                                CHAIN_MODE_PERSISTENT
                                if is_new_mainline
                                else CHAIN_MODE_TEMP
                            ),
                            "play_mode": play_mode,
                            "branch_id": branch_id,
                            "role_visibility_policy": (
                                (get_chain(state, chain_id) or {}).get(
                                    "role_visibility_policy"
                                )
                                or ""
                            ),
                                "nested": is_nested_new_chain,
                                "source": plan_source,
                                "turn_id": ctx.turn_id,
                            },
                            canon=True,
                        )
                result_payload = {
                    "next": str(dynamic_node.get("id") or ""),
                    "branch_id": str(branch_id),
                    "chain_id": chain_id,
                    "parent_chain_id": parent_chain_id,
                    "depth": int(branch_depth),
                    "mode": mode,
                    "role": branch_role_for_mode(mode),
                    "nodes": branch_nodes,
                    "source": plan_source,
                    "archived_count": len(archived_path),
                }
                if is_new_branch_creation:
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "story.branch.entered",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "branch_id": branch_id,
                            "anchor_node_id": anchor_node_id,
                            "return_to": return_target,
                            "node_ids": branch_node_ids,
                            "depth": branch_depth,
                            "mode": mode,
                            "role": branch_role_for_mode(mode),
                            "archived_count": len(archived_path),
                            "archived_from_node_id": (
                                return_target
                                if is_new_mainline
                                and archived_path
                                and not is_nested_new_chain
                                else ""
                            ),
                            "source": plan_source,
                            "player_action": str(action or "")[:160],
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
                for order, item in enumerate(branch_nodes, start=1):
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "story.node.generated",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "node_id": item.get("id"),
                            "source_node_id": (
                                node_id
                                if order == 1
                                else branch_nodes[order - 2].get("id")
                            ),
                            "target_node_id": (
                                (item.get("links") or [{}])[0].get("to") or ""
                            ),
                            "title": item.get("title"),
                            "summary": item.get("summary"),
                            "branch_id": branch_id,
                            "branch_mode": mode,
                            "role": branch_role_for_mode(mode),
                            "branch_order": order,
                            "branch_depth": branch_depth,
                            "proposed_by": plan_source,
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
            else:
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "story.node.rejected",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "source_node_id": node_id,
                        "reason": rejection_reason or "invalid_or_limit",
                        "turn_id": ctx.turn_id,
                    },
                    canon=False,
                )
        else:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "story.node.rejected",
                "dm",
                "dm",
                "system",
                None,
                {
                    "source_node_id": node_id,
                    "reason": rejection_reason,
                    "turn_id": ctx.turn_id,
                },
                canon=False,
            )
        return result_payload

    def _handle_propose_story_chain(self, ctx: GameContext, args: dict) -> dict:
        """主持 Agent 触发故事链路事件：异步创建新链任务，立即返回 pending。"""
        from app.application.agent_job_service import enqueue
        from app.domain.story_chain import create_child_chain, root_chain

        if str(getattr(ctx.room, "status", "") or "") != "playing":
            raise ValueError("只有对局进行中才能触发故事链路")
        state = self._scene_state(ctx)
        policy = story_chain_policy(
            {
                **state,
                "story_source": state.get("story_source")
                or getattr(ctx.room, "story_source", ""),
            }
        )
        if not policy.get("story_chain_allowed"):
            code = str(policy.get("story_chain_disabled_code") or "")
            reason = str(policy.get("story_chain_disabled_reason") or "")
            raise ValueError(f"{code}: {reason}" if code else reason)
        if state.get("ending_id"):
            raise ValueError("本局已经结束")
        action = " ".join(str(args.get("action") or "").split()).strip()
        if not action:
            raise ValueError("缺少新故事链路方向 action")
        # 取消/替换该房间尚未完成的生成任务，避免并发重复生成。
        from app.domain.story_chain import list_chains
        from app.infrastructure.db.models import AgentJob
        from sqlalchemy import select

        superseded_ids: list[str] = []
        for existing_chain in list_chains(state):
            if (
                str(existing_chain.get("status") or "") == "generating"
                and str(existing_chain.get("mode") or "") == CHAIN_MODE_PERSISTENT
            ):
                existing_id = str(existing_chain.get("chain_id") or "")
                if existing_id:
                    finish_chain(
                        state,
                        existing_id,
                        status="cancelled",
                        summary="被新的故事链路请求替换",
                    )
                    superseded_ids.append(existing_id)
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "story.chain.cancelled",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "chain_id": existing_id,
                            "reason": "superseded",
                            "turn_id": ctx.turn_id,
                        },
                        canon=False,
                    )
        if superseded_ids:
            pending_jobs = list(
                ctx.session.scalars(
                    select(AgentJob).where(
                        AgentJob.room_id == ctx.room.id,
                        AgentJob.kind == "story_chain_generate",
                        AgentJob.status.in_(["pending", "processing"]),
                    )
                ).all()
            )
            for job_row in pending_jobs:
                job_payload = job_row.payload_json or {}
                if str(job_payload.get("chain_id") or "") in superseded_ids:
                    job_row.status = "cancelled"
                    job_row.last_error = "superseded by a newer story chain request"
        reason = str(args.get("reason") or "").strip()[:240]
        evidence = str(args.get("evidence") or "").strip()[:400]
        node_id = str(state.get("current_node_id") or "")
        active = active_branch(state)
        nested = False
        parent_chain_id = ""
        if active:
            if (
                normalize_branch_mode(active.get("mode")) in NEW_MAINLINE_MODES
                and node_id in set(active.get("node_ids") or [])
            ):
                nested = True
                parent_chain_id = str(active.get("chain_id") or "")
            else:
                raise ValueError("已有进行中的动态分支，暂不能开启新故事链路")
        max_rooms = max(0, int(settings.story_dynamic_branch_max_rooms or 0))
        if branch_room_count(state) >= max_rooms:
            raise ValueError("本局动态分支次数已达上限")
        play_mode = room_play_mode(ctx.room)
        parent_record = (
            get_chain(state, parent_chain_id) or root_chain(state)
            if parent_chain_id
            else root_chain(state)
        )
        parent_depth = int((parent_record or {}).get("depth") or 0)
        if parent_record:
            parent_chain_id = str(
                parent_record.get("chain_id") or parent_chain_id
            )
        if parent_depth + 1 > max(1, int(settings.story_chain_max_depth or 4)):
            raise ValueError("故事链路嵌套深度已达上限")
        chain = create_child_chain(
            state,
            parent_chain_id=parent_chain_id,
            mode=CHAIN_MODE_PERSISTENT,
            play_mode=play_mode,
            summary=action,
            trigger={
                "reason": "host_trigger",
                "trigger_reason": reason,
                "evidence": evidence,
                "player_action": action[:200],
                "turn_id": ctx.turn_id,
                "anchor_node_id": node_id,
                "nested": nested,
            },
            archived_path=[],
            budget={
                "max_nodes": int(
                    settings.story_dynamic_branch_fork_max_nodes or 12
                ),
                "max_turns": int(
                    settings.story_dynamic_branch_fork_max_turns or 12
                ),
                "token_budget": int(
                    settings.story_dynamic_branch_fork_token_budget or 0
                ),
                "reserved_tokens": int(
                    settings.story_chain_job_token_reserve or 2000
                ),
            },
            max_depth=max(1, int(settings.story_chain_max_depth or 4)),
            max_chains=max(1, int(settings.story_chain_max_chains or 24)),
        )
        if chain is None:
            raise ValueError("故事链路数量或深度已达上限")
        chain_id = str(chain.get("chain_id") or "")
        job = enqueue(
            ctx.session,
            ctx.room.id,
            "story_chain_generate",
            {
                "room_id": int(ctx.room.id),
                "chain_id": chain_id,
                "action": action,
                "profile_id": getattr(ctx.member, "profile_id", None),
                "member_id": getattr(ctx.member, "id", None),
                "turn_id": ctx.turn_id,
                "nested": nested,
                "parent_branch_id": (
                    str(active.get("branch_id") or "") if nested else ""
                ),
            },
        )
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "story.chain.triggered",
            "table",
            "table",
            "system",
            None,
            {
                "chain_id": chain_id,
                "parent_chain_id": str(chain.get("parent_chain_id") or ""),
                "depth": int(chain.get("depth") or 0),
                "play_mode": play_mode,
                "role_visibility_policy": str(
                    chain.get("role_visibility_policy") or ""
                ),
                "action": action[:160],
                "reason": reason,
                "evidence": evidence,
                "nested": nested,
                "job_id": job.id,
                "turn_id": ctx.turn_id,
            },
            canon=True,
        )
        self._save_scene_state(ctx, state)
        return {
            "queued": True,
            "chain_id": chain_id,
            "status": "generating",
            "job_id": job.id,
            "nested": nested,
            "play_mode": play_mode,
        }

