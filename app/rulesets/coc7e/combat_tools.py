"""CoC 战斗、急救、理智/神话等战斗相关工具插件（从 registry 拆出）。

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
from app.rulesets.coc7e.madness_service import MadnessService
from app.domain.ruleset_profiles import supports_capability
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
from app.rulesets.coc7e.keeper_policy import (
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

def _dice_rng(seed: int):
    """延迟读取 registry.DiceRng，保持测试/运行期替换骰子实现的一致性。"""
    from app.tools import registry as registry_module

    return registry_module.DiceRng(seed)


class CocCombatToolPlugin:
    """CoC 战斗、急救、理智/神话等战斗相关工具插件"""

    plugin_id = "coc_combat"
    handler_keys = ('coc_combat_start', 'coc_attack', 'coc_combat_end_turn', 'coc_combat_end', 'coc_psychoanalysis', 'coc_death_save', 'coc_first_aid', 'coc_mythos_gain')
    handler_methods = (
        '_coc_combat_state',
        '_coc_room_character_for_combatant',
        '_coc_validate_party_turn',
        '_coc_pick_enemy_target',
        '_coc_record_combat_end',
        '_coc_combat_round_tick',
        '_coc_auto_enemy_attack',
        '_coc_run_enemy_turns',
        '_coc_advance_and_run',
        '_coc_apply_damage_to_combatant',
        '_handle_coc_combat_start',
        '_handle_coc_attack',
        '_handle_coc_combat_end_turn',
        '_handle_coc_combat_end',
        '_handle_coc_psychoanalysis',
        '_handle_coc_death_save',
        '_handle_coc_first_aid',
        '_handle_coc_mythos_gain',
    )

    def _coc_combat_state(
        self, ctx: GameContext
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        state = self._scene_state(ctx)
        combat = state.get("combat")
        if not isinstance(combat, dict) or not combat.get("active"):
            raise ValueError("当前没有进行中的战斗")
        return state, combat

    def _coc_room_character_for_combatant(
        self, ctx: GameContext, combatant: dict[str, Any]
    ) -> Any | None:
        if combatant.get("kind") != "pc":
            return None
        try:
            member_id = int(combatant.get("member_id") or 0)
        except (TypeError, ValueError):
            member_id = 0
        if not member_id:
            return None
        return self.repo.get_room_character_for_member(
            ctx.session, ctx.room.id, member_id
        )

    def _coc_validate_party_turn(
        self,
        ctx: GameContext,
        combat: dict[str, Any],
        actor_key: Any,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        current = combat_rules.current_combatant(combat)
        if current is None:
            raise ValueError("战斗已结束或没有可行动角色")
        raw = str(actor_key or "").strip()
        actor = combat_rules.find_combatant(combat, raw) if raw else current
        if actor is None:
            raise ValueError(f"找不到行动角色：{raw}")
        if actor.get("id") != current.get("id"):
            raise ValueError(
                f"现在不是 {actor.get('name')} 的回合，当前行动者是 {current.get('name')}"
            )
        if actor.get("side") != "party":
            raise ValueError("敌方回合由引擎自动结算，玩家只需行动自己的角色")
        if actor.get("defeated") or int(actor.get("hp") or 0) <= 0:
            raise ValueError(f"{actor.get('name')} 无法行动")
        room_character = self._coc_room_character_for_combatant(ctx, actor)
        if room_character is not None:
            sheet = active_sheet(room_character)
            conditions = set(sheet.get("conditions") or [])
            if conditions & {"死亡", "濒死", "昏迷"} or str(
                sheet.get("lifecycle_status") or ""
            ) in {"dead", "dying", "unconscious", "permanent_madness"}:
                raise ValueError(f"{actor.get('name')} 无法行动")
        return actor, current

    def _coc_pick_enemy_target(
        self, combat: dict[str, Any], target_key: Any
    ) -> dict[str, Any]:
        targets = combat_rules.alive_combatants(combat, side="foe")
        if not targets:
            raise ValueError("没有可攻击的敌人")
        raw = str(target_key or "").strip()
        if not raw:
            if len(targets) == 1:
                return targets[0]
            raise ValueError("有多个敌人，请用 target 指定目标")
        target = combat_rules.find_combatant(combat, raw)
        if target is None:
            raise ValueError(f"找不到目标：{raw}")
        if target.get("side") != "foe":
            raise ValueError("不能攻击友方目标")
        if target.get("defeated") or int(target.get("hp") or 0) <= 0:
            raise ValueError("目标已经倒下")
        return target

    def _coc_record_combat_end(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> None:
        combat = state.get("combat")
        if not isinstance(combat, dict) or combat.get("active"):
            return
        if combat.get("end_recorded"):
            return
        combat["end_recorded"] = True
        summary = combat_rules.combat_summary(combat)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.ended",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            {
                "outcome": summary.get("outcome"),
                "ended_reason": summary.get("ended_reason"),
                "round": summary.get("round"),
                "combatants": summary.get("combatants"),
            },
        )

    def _coc_combat_round_tick(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """新回合开始：未稳定的濒死角色累计濒死损失，达到上限死亡。"""
        combat = state.get("combat")
        if not isinstance(combat, dict) or not combat.get("active"):
            return []
        loss_per_round = int(COMBAT_RULES.get("dying_loss_per_round") or 1)
        results: list[dict[str, Any]] = []
        for combatant in (combat.get("combatants") or {}).values():
            if not isinstance(combatant, dict) or combatant.get("kind") != "pc":
                continue
            room_character = self._coc_room_character_for_combatant(ctx, combatant)
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            conditions = list(sheet.get("conditions") or [])
            lifecycle = str(sheet.get("lifecycle_status") or "")
            if (
                "濒死" not in conditions
                or "稳定" in conditions
                or "死亡" in conditions
                or lifecycle in {"dead", "permanent_madness"}
            ):
                continue
            combat_block = dict(sheet.get("combat") or {})
            loss_total = int(combat_block.get("dying_loss") or 0) + loss_per_round
            max_hp = int(
                (sheet.get("derived") or {}).get("max_hp")
                or combatant.get("max_hp")
                or 1
            )
            died = loss_total >= max_hp
            if died:
                if "死亡" not in conditions:
                    conditions.append("死亡")
                sheet["lifecycle_status"] = "dead"
                combat_block["dying"] = False
                combat_block["unconscious"] = True
            combat_block["dying_loss"] = loss_total
            combat_block["conditions"] = list(conditions)
            sheet["conditions"] = conditions
            sheet["combat"] = combat_block
            self.repo.update_character(ctx.session, room_character, sheet)
            if died:
                combat_rules.mark_defeated(combatant, reason="dead")
            else:
                self._coc_sync_combatant_from_sheet(combatant, sheet)
            payload = {
                "combatant_id": combatant.get("id"),
                "name": combatant.get("name"),
                "round": int(combat.get("round") or 1),
                "dying_loss": loss_total,
                "max_hp": max_hp,
                "died": died,
                "conditions": list(conditions),
            }
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "combat.died" if died else "combat.dying_tick",
                "table",
                ctx.visibility or "table",
                "system",
                None,
                payload,
            )
            results.append(payload)
        return results

    def _coc_auto_enemy_attack(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        enemy: dict[str, Any],
        target: dict[str, Any],
    ) -> dict[str, Any]:
        combat = state.get("combat") or {}
        target_rc = self._coc_room_character_for_combatant(ctx, target)
        target_sheet = active_sheet(target_rc) if target_rc is not None else {}
        derived = target_sheet.get("derived") or {}
        defender_target = int(
            skill_base(target_sheet, "dodge")
            or derived.get("dodge")
            or 25
        )
        defending = bool(target.get("defending"))
        if defending:
            target["defending"] = False
        data = dict(enemy.get("data") or {})
        attack_skill = int(
            data.get("attack_skill")
            or DEFAULT_ENEMY_PROFILE["attack_skill"]
        )
        damage_expr = str(
            data.get("damage") or DEFAULT_ENEMY_PROFILE["damage"]
        )
        outcome = resolve_opposed_attack(
            attacker_target=attack_skill,
            defender_target=defender_target,
            attacker_damage=damage_expr,
            attacker_bonus_damage="0",
            defender_bonus_dice=1 if defending else 0,
            attacker_label=f"{enemy.get('name')}攻击",
            defender_label=f"{target.get('name')}闪避",
            rng=_dice_rng(settings.dice_seed),
        )
        hp_before = int(target.get("hp") or 0)
        damage_detail: dict[str, Any] = {}
        if outcome["hit"]:
            damage_detail = self._coc_apply_damage_to_combatant(
                ctx, state, target, int(outcome["damage"])
            )
        payload = {
            "kind": "attack",
            "skill": str(data.get("skill") or DEFAULT_ENEMY_PROFILE["skill"]),
            "roll": outcome["attacker_roll"],
            "target": outcome["attacker_target"],
            "degree": outcome["degree"],
            "success": outcome["success"],
            "state": outcome["state"],
            "detail": outcome["detail"],
            "attack_degree": outcome["attacker_degree"],
            "attack_success": outcome["attacker_success"],
            "defense_roll": outcome["defender_roll"],
            "defense_target": outcome["defender_target"],
            "defense_degree": outcome["defender_degree"],
            "defense_success": outcome["defender_success"],
            "opposed_winner": outcome["opposed_winner"],
            "hit": outcome["hit"],
            "damage": int(outcome["damage"]) if outcome["hit"] else 0,
            "damage_detail": damage_detail,
            "target_hp_before": hp_before,
            "target_hp_after": damage_detail.get("after", hp_before),
            "target_conditions": damage_detail.get("conditions")
            or list(target.get("conditions") or []),
            "major_wound_checks": damage_detail.get("major_wound_checks") or [],
            "auto": True,
            "actor": {"id": enemy.get("id"), "name": enemy.get("name")},
            "target_id": target.get("id"),
            "target_name": target.get("name"),
            "defending_bonus_die": defending,
            "combat_round": int(combat.get("round") or 1),
            "turn_id": ctx.turn_id,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.attack",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        return payload

    def _coc_run_enemy_turns(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> dict[str, Any]:
        combat = state.get("combat")
        if not isinstance(combat, dict):
            return {"auto_actions": [], "round_ticks": []}
        auto_actions: list[dict[str, Any]] = []
        round_ticks: list[dict[str, Any]] = []
        guard = 0
        while combat.get("active") and guard < 50:
            current = combat_rules.current_combatant(combat)
            if current is None or current.get("side") != "foe":
                break
            targets = combat_rules.alive_combatants(combat, side="party")
            if not targets:
                combat_rules.refresh_outcome(combat)
                break
            auto_actions.append(
                self._coc_auto_enemy_attack(ctx, state, current, targets[0])
            )
            combat_rules.refresh_outcome(combat)
            if not combat.get("active"):
                break
            advance = combat_rules.advance_turn(combat)
            if advance.get("round_advanced"):
                round_ticks.extend(self._coc_combat_round_tick(ctx, state))
                combat_rules.refresh_outcome(combat)
            guard += 1
        if not combat.get("active"):
            self._coc_record_combat_end(ctx, state)
        return {"auto_actions": auto_actions, "round_ticks": round_ticks}

    def _coc_advance_and_run(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> dict[str, Any]:
        combat = state.get("combat")
        if not isinstance(combat, dict):
            return {"auto_actions": [], "round_ticks": []}
        round_ticks: list[dict[str, Any]] = []
        combat_rules.refresh_outcome(combat)
        if combat.get("active"):
            advance = combat_rules.advance_turn(combat)
            if advance.get("round_advanced"):
                round_ticks.extend(self._coc_combat_round_tick(ctx, state))
            combat_rules.refresh_outcome(combat)
        enemy_result = self._coc_run_enemy_turns(ctx, state)
        round_ticks.extend(enemy_result.get("round_ticks") or [])
        if not combat.get("active"):
            self._coc_record_combat_end(ctx, state)
        return {
            "auto_actions": enemy_result.get("auto_actions") or [],
            "round_ticks": round_ticks,
        }

    def _coc_apply_damage_to_combatant(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        target: dict[str, Any],
        damage: int,
    ) -> dict[str, Any]:
        damage = max(0, int(damage or 0))
        if target.get("kind") == "pc":
            room_character = self._coc_room_character_for_combatant(ctx, target)
            if room_character is None:
                raise ValueError(f"找不到角色卡：{target.get('name')}")
            sheet_before = active_sheet(room_character)
            hp_before = int((sheet_before.get("derived") or {}).get("hp", 0) or 0)
            proposal = EffectProposal(
                proposal_id=new_proposal_id(),
                changes=(
                    EffectChange(
                        path="hp",
                        op="add",
                        value=-damage,
                        reason="combat_damage",
                    ),
                ),
                source_type="combat",
                source_id=str(target.get("id") or ""),
                turn_id=ctx.turn_id,
            )
            effect = self.effects.propose_and_apply(
                ctx.session, ctx.room, room_character, proposal, ctx.ruleset
            )
            if effect.get("rejected"):
                first = effect["rejected"][0]
                raise ValueError(first.get("reason", "伤害被拒绝"))
            conditions_info = self._after_effect_applied(
                ctx,
                effect.get("applied") or [],
                room_character=room_character,
                state=state,
            )
            sheet_after = active_sheet(room_character)
            hp_after = int((sheet_after.get("derived") or {}).get("hp", 0) or 0)
            self._coc_sync_combatant_from_sheet(target, sheet_after)
            return {
                "kind": "pc",
                "before": hp_before,
                "after": hp_after,
                "damage": damage,
                "conditions": list(sheet_after.get("conditions") or []),
                "major_wound_checks": conditions_info.get("major_wound_checks")
                or [],
                "dying": bool(conditions_info.get("dying")),
                "unconscious": bool(conditions_info.get("unconscious")),
                "stabilized": bool(conditions_info.get("stabilized")),
            }
        before = int(target.get("hp") or 0)
        after = max(0, before - damage)
        combat_rules.set_hp(target, after)
        conditions = list(target.get("conditions") or [])
        if after <= 0:
            if "倒地" not in conditions:
                conditions.append("倒地")
            target["conditions"] = conditions
            combat_rules.mark_defeated(target, reason="defeated", hp=0)
        return {
            "kind": "enemy",
            "before": before,
            "after": after,
            "damage": damage,
            "conditions": conditions,
        }

    def _handle_coc_combat_start(self, ctx: GameContext, args: dict) -> dict:
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            raise ValueError("只有 CoC 规则支持该战斗工具")
        state = self._scene_state(ctx)
        existing = state.get("combat")
        if isinstance(existing, dict) and existing.get("active"):
            raise ValueError("已有进行中的战斗，不能重复开始")
        enemy_specs = args.get("enemies")
        if not isinstance(enemy_specs, list) or not enemy_specs:
            raise ValueError("至少需要一名敌人")
        combatants: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, spec in enumerate(enemy_specs):
            if not isinstance(spec, dict):
                continue
            name = str(spec.get("name") or "").strip()
            if not name:
                raise ValueError("敌人缺少名称")
            raw_id = str(spec.get("id") or f"enemy_{index + 1}").strip().lower()
            if not raw_id:
                raw_id = f"enemy_{index + 1}"
            cid = f"enemy:{raw_id}"
            if cid in seen_ids:
                raise ValueError(f"敌人 id 重复：{raw_id}")
            seen_ids.add(cid)
            hp = max(1, int(spec.get("hp") or DEFAULT_ENEMY_PROFILE["hp"]))
            dex = max(
                0,
                min(100, int(spec.get("dex") or DEFAULT_ENEMY_PROFILE["dex"])),
            )
            attack_skill = max(
                1,
                min(
                    100,
                    int(
                        spec.get("attack_skill")
                        or DEFAULT_ENEMY_PROFILE["attack_skill"]
                    ),
                ),
            )
            dodge = max(
                1,
                min(
                    100,
                    int(spec.get("dodge") or DEFAULT_ENEMY_PROFILE["dodge"]),
                ),
            )
            damage = str(spec.get("damage") or DEFAULT_ENEMY_PROFILE["damage"])
            skill = str(spec.get("skill") or DEFAULT_ENEMY_PROFILE["skill"])
            combatants.append(
                {
                    "id": cid,
                    "kind": "enemy",
                    "side": "foe",
                    "name": name,
                    "initiative": dex,
                    "hp": hp,
                    "max_hp": hp,
                    "conditions": [],
                    "defeated": False,
                    "defeated_reason": "",
                    "defending": False,
                    "data": {
                        "attack_skill": attack_skill,
                        "dodge": dodge,
                        "damage": damage,
                        "skill": skill,
                    },
                }
            )
        if not combatants:
            raise ValueError("至少需要一名合法敌人")

        members = self.repo.list_members(ctx.session, ctx.room.id)
        if ctx.scene_id and ctx.scene_id != "main":
            members = [item for item in members if item.id == ctx.member.id]
        party: list[dict[str, Any]] = []
        for member in members:
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            lifecycle = str(sheet.get("lifecycle_status") or "")
            if lifecycle in {"dead", "permanent_madness"}:
                continue
            derived = sheet.get("derived") or {}
            hp = int(derived.get("hp", 0) or 0)
            max_hp = int(derived.get("max_hp", hp) or hp)
            dex = int((sheet.get("characteristics") or {}).get("dex", 50) or 0)
            combatant = {
                "id": f"pc:{member.id}",
                "kind": "pc",
                "side": "party",
                "name": str(sheet.get("name") or f"玩家{member.id}"),
                "member_id": member.id,
                "profile_id": member.profile_id,
                "initiative": dex,
                "hp": hp,
                "max_hp": max_hp,
                "conditions": list(sheet.get("conditions") or []),
                "defeated": False,
                "defeated_reason": "",
                "defending": False,
                "data": {},
            }
            self._coc_sync_combatant_from_sheet(combatant, sheet)
            party.append(combatant)
        if not party:
            raise ValueError("队伍没有可参战角色")
        encounter_id = (
            f"combat:{ctx.room.id}:{ctx.turn_id or secrets.token_hex(4)}"
        )
        combat = combat_rules.start_encounter(
            party + combatants, encounter_id=encounter_id
        )
        state["combat"] = combat
        reason = str(args.get("reason") or "").strip()
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.started",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            {"reason": reason, **combat_rules.combat_summary(combat)},
        )
        advanced = self._coc_run_enemy_turns(ctx, state)
        self._save_scene_state(ctx, state)
        return {
            "started": True,
            "reason": reason,
            **combat_rules.combat_summary(combat),
            "combat": combat_rules.combat_summary(combat),
            "auto_actions": advanced.get("auto_actions") or [],
            "round_ticks": advanced.get("round_ticks") or [],
        }

    def _handle_coc_attack(self, ctx: GameContext, args: dict) -> dict:
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            return self._run_check(
                ctx, {**args, "kind": "attack"}, hidden=False
            )
        state = self._scene_state(ctx)
        combat = state.get("combat")
        if not isinstance(combat, dict) or not combat.get("active"):
            # 未进入战斗时保留旧行为：单次攻击检定。
            return self._run_check(
                ctx, {**args, "kind": "attack"}, hidden=False
            )
        actor, _current = self._coc_validate_party_turn(
            ctx, combat, args.get("actor")
        )
        # 主动攻击会解除之前的防御姿态。
        actor["defending"] = False
        actor_rc = self._coc_room_character_for_combatant(ctx, actor)
        if actor_rc is None:
            raise ValueError(f"找不到角色卡：{actor.get('name')}")
        actor_sheet = active_sheet(actor_rc)
        target = self._coc_pick_enemy_target(combat, args.get("target"))
        weapon_key = str(args.get("weapon") or "").strip()
        skill = str(args.get("skill") or "").strip()
        damage_expr = str(args.get("damage") or "").strip()
        weapon_name = ""
        if weapon_key:
            weapons = list((actor_sheet.get("combat") or {}).get("weapons") or [])
            weapon = next(
                (
                    item
                    for item in weapons
                    if isinstance(item, dict)
                    and weapon_key.casefold()
                    in {
                        str(item.get("id") or "").casefold(),
                        str(item.get("name") or "").casefold(),
                    }
                ),
                None,
            )
            if weapon is None:
                # 模型可能把“拳头/徒手”等战斗描述填进 weapon；角色卡没有该
                # 武器时按给定 skill/damage 或默认徒手结算，不把语义差异升级成失败。
                weapon_name = weapon_key
            else:
                weapon_name = str(weapon.get("name") or weapon_key)
                skill = skill or str(weapon.get("skill") or "fighting_brawl")
                damage_expr = damage_expr or str(weapon.get("damage") or "1d6")
        if not skill:
            skill = "fighting_brawl"
        if not damage_expr:
            damage_expr = "1d6"
        attacker_target = skill_base(actor_sheet, skill)
        if attacker_target <= 0:
            raise ValueError(f"攻击技能无法使用：{skill}")
        derived = actor_sheet.get("derived") or {}
        damage_bonus = str(derived.get("damage_bonus") or "0")
        if skill.startswith("firearms"):
            damage_bonus = "0"
        enemy_data = dict(target.get("data") or {})
        defender_target = int(
            enemy_data.get("dodge") or DEFAULT_ENEMY_PROFILE["dodge"]
        )
        outcome = resolve_opposed_attack(
            attacker_target=attacker_target,
            defender_target=defender_target,
            attacker_damage=damage_expr,
            attacker_bonus_damage=damage_bonus,
            defender_bonus_dice=0,
            attacker_label=str(actor.get("name") or "攻击者"),
            defender_label=str(target.get("name") or "目标"),
            rng=_dice_rng(settings.dice_seed),
        )
        hp_before = int(target.get("hp") or 0)
        damage_detail: dict[str, Any] = {}
        if outcome["hit"]:
            damage_detail = self._coc_apply_damage_to_combatant(
                ctx, state, target, int(outcome["damage"])
            )
        payload = {
            "kind": "attack",
            "skill": skill,
            "weapon": weapon_name,
            "roll": outcome["attacker_roll"],
            "target": outcome["attacker_target"],
            "degree": outcome["degree"],
            "success": outcome["success"],
            "state": outcome["state"],
            "detail": outcome["detail"],
            "attack_degree": outcome["attacker_degree"],
            "attack_success": outcome["attacker_success"],
            "defense_roll": outcome["defender_roll"],
            "defense_target": outcome["defender_target"],
            "defense_degree": outcome["defender_degree"],
            "defense_success": outcome["defender_success"],
            "opposed_winner": outcome["opposed_winner"],
            "hit": outcome["hit"],
            "damage": int(outcome["damage"]) if outcome["hit"] else 0,
            "damage_detail": damage_detail,
            "target_id": target.get("id"),
            "target_name": target.get("name"),
            "target_hp_before": hp_before,
            "target_hp_after": damage_detail.get("after", hp_before),
            "target_conditions": damage_detail.get("conditions")
            or list(target.get("conditions") or []),
            "major_wound_checks": damage_detail.get("major_wound_checks")
            or [],
            "actor": {"id": actor.get("id"), "name": actor.get("name")},
            "combat_round": int(combat.get("round") or 1),
            "turn_id": ctx.turn_id,
        }
        if int(actor.get("member_id") or 0) == int(ctx.member.id):
            ctx.check_states.append(str(payload.get("state") or ""))
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.attack",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        advanced = self._coc_advance_and_run(ctx, state)
        self._save_scene_state(ctx, state)
        return {
            **payload,
            "auto_actions": advanced.get("auto_actions") or [],
            "round_ticks": advanced.get("round_ticks") or [],
            "combat": combat_rules.combat_summary(state.get("combat") or {}),
        }

    def _handle_coc_combat_end_turn(self, ctx: GameContext, args: dict) -> dict:
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            raise ValueError("只有 CoC 规则支持该战斗工具")
        state, combat = self._coc_combat_state(ctx)
        actor, _current = self._coc_validate_party_turn(
            ctx, combat, args.get("actor")
        )
        defend = bool(args.get("defend"))
        actor["defending"] = defend
        payload = {
            "kind": "combat_turn",
            "actor": {"id": actor.get("id"), "name": actor.get("name")},
            "defend": defend,
            "defending": bool(actor.get("defending")),
            "description": str(args.get("description") or ""),
            "round": int(combat.get("round") or 1),
            "turn_id": ctx.turn_id,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.turn",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        advanced = self._coc_advance_and_run(ctx, state)
        self._save_scene_state(ctx, state)
        return {
            **payload,
            "auto_actions": advanced.get("auto_actions") or [],
            "round_ticks": advanced.get("round_ticks") or [],
            "combat": combat_rules.combat_summary(state.get("combat") or {}),
        }

    def _handle_coc_combat_end(self, ctx: GameContext, args: dict) -> dict:
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            raise ValueError("只有 CoC 规则支持该战斗工具")
        state = self._scene_state(ctx)
        combat = state.get("combat")
        if not isinstance(combat, dict) or not combat.get("active"):
            raise ValueError("当前没有进行中的战斗")
        outcome = str(args.get("outcome") or "fled")
        if outcome not in {"fled", "resolved"}:
            raise ValueError("outcome 必须是 fled 或 resolved")
        reason = str(args.get("reason") or "").strip()
        combat_rules.end_encounter(combat, outcome=outcome, reason=reason)
        self._coc_record_combat_end(ctx, state)
        self._save_scene_state(ctx, state)
        return {
            **combat_rules.combat_summary(combat),
            "ended": True,
            "combat": combat_rules.combat_summary(combat),
        }

    def _handle_coc_psychoanalysis(self, ctx: GameContext, args: dict) -> dict:
        """精神分析治疗：每日一次，成功可恢复长期疯狂并回复少量 SAN。"""
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            raise ValueError("只有 CoC 规则支持精神分析")
        actor_key = str(args.get("actor") or "").strip()
        if actor_key.startswith("pc:"):
            actor_key = actor_key.split(":", 1)[1]
        actor_rc, actor_sheet, actor_name = self._resolve_check_actor(
            ctx, actor_key
        )
        target_key = str(args.get("target") or "").strip()
        if target_key.startswith("pc:"):
            target_key = target_key.split(":", 1)[1]
        if target_key:
            target_rc, target_sheet, target_name = self._resolve_check_actor(
                ctx, target_key
            )
        else:
            target_rc, target_sheet, target_name = (
                actor_rc,
                actor_sheet,
                actor_name,
            )
        conditions = list(target_sheet.get("conditions") or [])
        madness = dict(target_sheet.get("madness") or {})
        if (
            madness.get("permanent")
            or "永久疯狂" in conditions
            or str(target_sheet.get("lifecycle_status") or "")
            in {"dead", "permanent_madness"}
            or "死亡" in conditions
        ):
            raise ValueError("永久疯狂或死亡无法通过精神分析恢复")
        derived = target_sheet.get("derived") or {}
        san_before = int(derived.get("san", target_sheet.get("sanity", 0)) or 0)
        max_san = int(derived.get("max_san", san_before) or san_before)
        long_term = (
            madness.get("indefinite")
            if isinstance(madness.get("indefinite"), dict)
            else None
        )
        if not long_term and san_before >= max_san:
            raise ValueError("目标没有长期疯狂或理智损失，不需要精神分析")

        state = self._scene_state(ctx)
        clock = MadnessService.current_world_clock(
            {
                **state,
                "world_clock_min": (
                    state.get("world_clock_min")
                    if state.get("world_clock_min") is not None
                    else (ctx.shared_state or {}).get("world_clock_min", 0)
                ),
            }
        )
        interval = int(RECOVERY_RULES.get("therapy_interval_min") or 1440)
        last_clock = madness.get("therapy_last_world_clock_min")
        if last_clock is not None and clock - int(last_clock) < interval:
            raise ValueError(
                f"精神分析需要间隔 {interval} 世界分钟"
                f"（上次在第 {int(last_clock)} 分钟）"
            )
        outcome = CheckService(ctx.ruleset, ctx.pack, settings.dice_seed).resolve(
            actor_sheet, {"kind": "skill", "skill": "psychoanalysis"}
        )
        check_payload = outcome.to_payload()
        success = str(check_payload.get("state") or "") in {
            "success",
            "critical_success",
        } or bool(check_payload.get("success"))
        madness["therapy_last_world_clock_min"] = clock
        recovered_long_term = False
        long_term_info = dict(long_term) if long_term else {}
        san_after = san_before
        san_gain = 0
        if success:
            if long_term_info:
                conditions = [
                    item
                    for item in conditions
                    if not str(item).startswith("长期疯狂")
                ]
                madness.pop("indefinite", None)
                history = list(madness.get("history") or [])
                history.append(
                    {
                        "kind": "indefinite",
                        "id": long_term_info.get("id"),
                        "name": long_term_info.get("name"),
                        "recovered_world_clock_min": clock,
                    }
                )
                madness["history"] = history[-20:]
                recovered_long_term = True
            san_expr = str(RECOVERY_RULES.get("san_recovery") or "1d3")
            recovery_roll = _dice_rng(settings.dice_seed).roll(san_expr)
            san_after = min(max_san, san_before + max(0, int(recovery_roll.total)))
            san_gain = max(0, san_after - san_before)
            if san_gain:
                derived = dict(target_sheet.get("derived") or {})
                derived["san"] = san_after
                target_sheet["derived"] = derived
                if "sanity" in target_sheet:
                    target_sheet["sanity"] = san_after
        target_sheet["madness"] = madness
        target_sheet["conditions"] = conditions
        if isinstance(target_sheet.get("combat"), dict):
            target_sheet["combat"]["conditions"] = list(conditions)
        self.repo.update_character(ctx.session, target_rc, target_sheet)
        if MadnessService(self.repo).sync_state_flags(ctx.session, ctx.room, state):
            self._save_scene_state(ctx, state)
        payload = {
            "actor": {"name": actor_name},
            "target": {"name": target_name},
            "success": success,
            "check": check_payload,
            "recovered_long_term": recovered_long_term,
            "long_term": long_term_info,
            "san_before": san_before,
            "san_after": san_after,
            "san_gain": san_gain,
            "conditions": list(conditions),
            "world_clock_min": clock,
            "next_therapy_world_clock_min": clock + interval,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "sanity.therapy",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        if san_gain:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                ctx.visibility or "table",
                "system",
                None,
                {
                    "field": "sanity",
                    "before": san_before,
                    "after": san_after,
                    "reason": "psychoanalysis",
                },
            )
        return payload

    def _handle_coc_death_save(self, ctx: GameContext, args: dict) -> dict:
        sheet = active_sheet(ctx.room_character)
        conditions = list(sheet.get("conditions") or [])
        if "濒死" not in conditions:
            raise ValueError("角色当前没有濒死")
        check = self._handle_check(
            ctx,
            {
                "kind": "characteristic",
                "target_key": "con",
                "difficulty": str(args.get("difficulty") or "regular"),
            },
        )
        success = str(check.get("state") or "") in {
            "success",
            "critical_success",
        }
        combat_block = dict(sheet.get("combat") or {})
        if success:
            conditions = [item for item in conditions if item != "濒死"]
            if "稳定" not in conditions:
                conditions.append("稳定")
            if "昏迷" not in conditions:
                conditions.append("昏迷")
            sheet["lifecycle_status"] = "stable"
            combat_block["dying"] = False
            combat_block["unconscious"] = True
            combat_block["dying_loss"] = 0
        else:
            if "死亡" not in conditions:
                conditions.append("死亡")
            sheet["lifecycle_status"] = "dead"
            combat_block["dying"] = False
            combat_block["unconscious"] = True
        combat_block["conditions"] = list(conditions)
        sheet["conditions"] = conditions
        sheet["combat"] = combat_block
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        state = self._scene_state(ctx)
        combat = state.get("combat")
        if isinstance(combat, dict) and combat.get("active"):
            for combatant in (combat.get("combatants") or {}).values():
                if (
                    isinstance(combatant, dict)
                    and combatant.get("kind") == "pc"
                    and int(combatant.get("member_id") or 0)
                    == int(ctx.member.id)
                ):
                    self._coc_sync_combatant_from_sheet(combatant, sheet)
            combat_rules.refresh_outcome(combat)
            if not combat.get("active"):
                self._coc_record_combat_end(ctx, state)
            self._save_scene_state(ctx, state)
        payload = {
            "success": success,
            "check": check,
            "conditions": conditions,
            "lifecycle_status": sheet["lifecycle_status"],
            "dying": bool(combat_block.get("dying")),
            "stabilized": success,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.death_save",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        return payload

    def _handle_coc_first_aid(self, ctx: GameContext, args: dict) -> dict:
        if not supports_capability(ctx.ruleset.descriptor, "coc_tools"):
            raise ValueError("只有 CoC 规则支持急救")
        actor_key = str(args.get("actor") or "").strip()
        if actor_key.startswith("pc:"):
            actor_key = actor_key.split(":", 1)[1]
        actor_rc, actor_sheet, actor_name = self._resolve_check_actor(
            ctx, actor_key
        )
        target_key = str(args.get("target") or "").strip()
        if target_key.startswith("pc:"):
            target_key = target_key.split(":", 1)[1]
        if target_key:
            target_rc, target_sheet, target_name = self._resolve_check_actor(
                ctx, target_key
            )
        else:
            target_rc, target_sheet, target_name = (
                actor_rc,
                actor_sheet,
                actor_name,
            )
        state = self._scene_state(ctx)
        combat = state.get("combat")
        in_combat = isinstance(combat, dict) and combat.get("active")
        if in_combat:
            actor_combatant = next(
                (
                    item
                    for item in (combat.get("combatants") or {}).values()
                    if isinstance(item, dict)
                    and item.get("kind") == "pc"
                    and int(item.get("member_id") or 0) == int(actor_rc.member_id)
                ),
                None,
            )
            if actor_combatant is None:
                raise ValueError("行动角色不在当前战斗中")
            current = combat_rules.current_combatant(combat)
            if current is None or current.get("id") != actor_combatant.get("id"):
                raise ValueError(
                    f"现在不是 {actor_name} 的回合，当前行动者是 "
                    f"{(current or {}).get('name', '无')}"
                )
            actor_conditions = set(actor_sheet.get("conditions") or [])
            if actor_conditions & {"死亡", "濒死", "昏迷"}:
                raise ValueError(f"{actor_name} 无法行动")
            actor_combatant["defending"] = False

        target_lifecycle = str(target_sheet.get("lifecycle_status") or "")
        if (
            target_lifecycle in {"dead", "permanent_madness"}
            or "死亡" in (target_sheet.get("conditions") or [])
        ):
            raise ValueError("目标已经死亡或永久疯狂，急救无效")
        conditions = list(target_sheet.get("conditions") or [])
        target_combat = dict(target_sheet.get("combat") or {})
        if target_combat.get("first_aid_used"):
            raise ValueError("本次伤势已经急救过，不能重复尝试")
        dying = "濒死" in conditions and "稳定" not in conditions
        if dying and actor_rc.id == target_rc.id:
            raise ValueError("濒死角色无法自行急救，需要队友或进行死亡豁免")
        derived = target_sheet.get("derived") or {}
        hp = int(derived.get("hp", 0) or 0)
        max_hp = int(derived.get("max_hp", hp) or hp)
        if not dying and hp >= max_hp:
            raise ValueError("目标生命值已满，不需要急救")

        healed = 0
        stabilized = False
        check_payload: dict[str, Any] = {}
        if dying:
            outcome = CheckService(
                ctx.ruleset, ctx.pack, settings.dice_seed
            ).resolve(actor_sheet, {"kind": "skill", "skill": "first_aid"})
            check_payload = outcome.to_payload()
            check_success = str(check_payload.get("state") or "") in {
                "success",
                "critical_success",
            } or bool(check_payload.get("success"))
            target_combat["first_aid_used"] = True
            if check_success:
                conditions = [item for item in conditions if item != "濒死"]
                if "稳定" not in conditions:
                    conditions.append("稳定")
                if "昏迷" not in conditions:
                    conditions.append("昏迷")
                target_sheet["lifecycle_status"] = "stable"
                target_combat["dying"] = False
                target_combat["unconscious"] = True
                target_combat["dying_loss"] = 0
                stabilized = True
            target_combat["conditions"] = list(conditions)
            target_sheet["conditions"] = conditions
            target_sheet["combat"] = target_combat
            self.repo.update_character(ctx.session, target_rc, target_sheet)
        else:
            heal = int(COMBAT_RULES.get("first_aid_heal") or 1)
            proposal = EffectProposal(
                proposal_id=new_proposal_id(),
                changes=(
                    EffectChange(
                        path="hp",
                        op="add",
                        value=heal,
                        reason="first_aid",
                    ),
                ),
                source_type="coc_first_aid",
                source_id=str(target_rc.member_id or target_name),
                turn_id=ctx.turn_id,
            )
            effect = self.effects.propose_and_apply(
                ctx.session, ctx.room, target_rc, proposal, ctx.ruleset
            )
            if effect.get("rejected"):
                first = effect["rejected"][0]
                raise ValueError(first.get("reason", "急救被拒绝"))
            applied = effect.get("applied") or []
            healed = int(applied[0].get("after", hp) if applied else hp + heal) - hp
            target_sheet = active_sheet(target_rc)
            target_combat = dict(target_sheet.get("combat") or {})
            target_combat["first_aid_used"] = True
            conditions = list(target_sheet.get("conditions") or [])
            new_hp = int((target_sheet.get("derived") or {}).get("hp", 0) or 0)
            if hp <= 0 and new_hp > 0:
                conditions = [
                    item
                    for item in conditions
                    if item not in {"濒死", "稳定", "昏迷"}
                ]
                target_sheet["lifecycle_status"] = "active"
                target_combat["dying"] = False
                target_combat["unconscious"] = False
                target_combat["dying_loss"] = 0
            target_combat["conditions"] = list(conditions)
            target_sheet["conditions"] = conditions
            target_sheet["combat"] = target_combat
            self.repo.update_character(ctx.session, target_rc, target_sheet)
        target_sheet = active_sheet(target_rc)
        if in_combat:
            for combatant in (combat.get("combatants") or {}).values():
                if (
                    isinstance(combatant, dict)
                    and combatant.get("kind") == "pc"
                    and int(combatant.get("member_id") or 0)
                    == int(target_rc.member_id)
                ):
                    self._coc_sync_combatant_from_sheet(combatant, target_sheet)
        payload = {
            "actor": {"name": actor_name},
            "target": {"name": target_name},
            "dying": dying,
            "stabilized": stabilized,
            "healed": healed,
            "check": check_payload,
            "conditions": list(target_sheet.get("conditions") or []),
            "lifecycle_status": target_sheet.get("lifecycle_status", ""),
            "hp": int(
                (target_sheet.get("derived") or {}).get("hp", 0) or 0
            ),
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "combat.first_aid",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            payload,
        )
        if in_combat:
            advanced = self._coc_advance_and_run(ctx, state)
            self._save_scene_state(ctx, state)
            payload["auto_actions"] = advanced.get("auto_actions") or []
            payload["round_ticks"] = advanced.get("round_ticks") or []
            payload["combat"] = combat_rules.combat_summary(
                state.get("combat") or {}
            )
        return payload

    def _handle_coc_mythos_gain(self, ctx: GameContext, args: dict) -> dict:
        amount = int(args.get("amount") or 0)
        if amount <= 0:
            raise ValueError("神话知识增量必须大于 0")
        sheet = active_sheet(ctx.room_character)
        mythos = dict(sheet.get("mythos") or {})
        before = int(mythos.get("cthulhu_mythos", 0) or 0)
        after = min(99, before + amount)
        mythos["cthulhu_mythos"] = after
        sheet["mythos"] = mythos
        derived = dict(sheet.get("derived") or {})
        max_san = max(0, 99 - after)
        derived["max_san"] = max_san
        if int(derived.get("san", sheet.get("sanity", 0)) or 0) > max_san:
            derived["san"] = max_san
            sheet["sanity"] = max_san
        sheet["derived"] = derived
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "mythos.gained",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            {
                "before": before,
                "after": after,
                "amount": after - before,
                "max_san": max_san,
                "source": str(args.get("source") or ""),
            },
        )
        state = self._scene_state(ctx)
        state["mythos"] = after
        self._save_scene_state(ctx, state)
        return {
            "before": before,
            "after": after,
            "max_san": max_san,
        }

