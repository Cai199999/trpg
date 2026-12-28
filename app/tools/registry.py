"""规则集作用域的工具网关。

- 工具白名单与参数 schema 由当前规则引擎提供；
- 通用工具（掷骰、地图、节点）在这里实现；
- 规则相关工具通过 handler_key 调用引擎的 resolve_check / apply_effects；
- 所有状态变更写事件，事件带房间锁定的规则版本。
"""

from __future__ import annotations

import copy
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
    active_branch,
    allocate_branch_id,
    branch_room_count,
    build_branch_summary,
    finish_branch,
    record_branch_turn,
    start_or_extend_branch,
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


@dataclass
class GameContext:
    session: Session
    room: Room
    member: RoomMember
    room_character: RoomCharacter
    scene: Scene
    run_sheet: dict
    ruleset: RuleSet
    pack: ContentPack | None = None
    # 本回合玩家行动原文：链接/结局的关键词选择需要它。
    action: str = ""
    # 本回合真实检定四态，供 resolve_node 决定分支与结局。
    check_states: list[str] = field(default_factory=list)
    # 同一次玩家行动触发的提问/推进共享 turn_id，便于按 Agent 串回放。
    turn_id: str = ""
    # 本回合可见性：table（全队）或 player:<profile_id>（单独行动）。
    visibility: str = "table"
    # 行动所属场景：main 为队伍共享场景，其他为并行单独场景。
    scene_id: str = "main"
    # 场景状态；main 场景为空时回退 room.state_json。
    state: dict | None = None
    # 主线共享状态：NPC 关系等世界状态写这里，再镜像到当前场景。
    shared_state: dict | None = None
    # 玩家在终局界面显式选择的结局路线（write_after_bell 等）。
    choice: str = ""
    # 本轮已经执行过的工具结果摘要，用于线索来源/角色同意校验。
    turn_tools: list[dict[str, Any]] = field(default_factory=list)


class ToolRegistry:
    """所有地图、角色、节点变更的唯一入口；agent 只能调用这里的工具。"""

    def __init__(
        self,
        repo: GameRepository,
        analytics: AnalyticsService | None = None,
    ) -> None:
        self.repo = repo
        self.analytics = analytics or AnalyticsService()
        self.secret_threads = SecretThreadService(repo, analytics=self.analytics)
        self.effects = EffectService(repo)
        self.traits = TraitService(repo)
        self.madness = MadnessService(repo)

    @staticmethod
    def _scene_state(ctx: GameContext) -> dict[str, Any]:
        # 深拷贝：工具会原地修改 combat 等嵌套结构；若只做浅拷贝，
        # SQLAlchemy 的旧 JSON 值会被一起改掉，重新赋值时可能被判为未变化而不落库。
        base = ctx.state if ctx.state is not None else (ctx.room.state_json or {})
        return copy.deepcopy(base)

    def _sync_scene_position(self, ctx: GameContext, state: dict[str, Any]) -> None:
        """节点推进后同步玩家位置；地图迷雾按玩家单独记录。"""
        if not ctx.scene_id or not ctx.member.profile_id:
            return
        node_id = str(state.get("current_node_id") or "")
        node = next(
            (
                item
                for item in (ctx.run_sheet.get("key_nodes") or [])
                if item.get("id") == node_id
            ),
            None,
        )
        position = str((node or {}).get("scene_id") or "")
        if not position:
            return
        shared = dict(ctx.room.state_json or {})
        player_zones = dict(shared.get("player_visible_zones") or {})
        zones = list(player_zones.get(str(ctx.member.profile_id)) or [])
        if position not in zones:
            zones.append(position)
        player_zones[str(ctx.member.profile_id)] = zones
        shared["player_visible_zones"] = player_zones
        state["player_visible_zones"] = player_zones
        if ctx.scene_id == "main":
            self.repo.update_state(ctx.session, ctx.room, shared)
            return
        zones = list(state.get("visible_zones") or [])
        if position not in zones:
            zones.append(position)
        state["visible_zones"] = zones
        positions = dict(shared.get("solo_positions") or {})
        scenes = dict(shared.get("scene_states") or {})
        participants = [int(item) for item in (scene.get("participants") or [])] or [
            ctx.member.profile_id
        ]
        for participant in participants:
            positions[str(participant)] = position
        shared["solo_positions"] = positions
        scene["scene_id"] = position
        scene_map = dict(scene.get("map") or {})
        zones = list(scene_map.get("zones") or [])
        for zone in zones:
            if zone.get("id") == position:
                zone["visible"] = True
        scene_map["zones"] = zones
        tokens = list(scene_map.get("tokens") or [])
        for token in tokens:
            token["position"] = position
            token["visible"] = True
        scene_map["tokens"] = tokens
        scene["map"] = scene_map
        scenes[ctx.scene_id] = scene
        shared["scene_states"] = scenes
        self.repo.update_state(ctx.session, ctx.room, shared)

    def _save_scene_state(self, ctx: GameContext, state: dict[str, Any]) -> None:
        """写回当前场景；单独场景写独立实体，不覆盖队伍共享状态。

        同一回合可能连续执行多个工具（例如先 form_conclusion 再
        resolve_node）。它们必须看到前一个工具刚写入的状态，否则后一个
        工具用回合开始时的旧快照回写，会静默抹掉结论/旗标/线索。
        """
        if ctx.scene_id and ctx.scene_id != "main":
            shared = dict(ctx.room.state_json or {})
            scenes = dict(shared.get("scene_states") or {})
            scene = dict(scenes.get(ctx.scene_id) or {})
            scene["state"] = state
            scenes[ctx.scene_id] = scene
            shared["scene_states"] = scenes
            self.repo.update_state(ctx.session, ctx.room, shared)
            ctx.state = state
            return
        # 合并后台 world clock 的最新值，防止工具回写旧快照把时钟回退或清空。
        latest_room = None
        if ctx.session is not None and getattr(ctx.room, "id", None) is not None:
            latest_room = ctx.session.scalar(
                select(Room).where(Room.id == ctx.room.id).with_for_update()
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
        self.repo.update_state(ctx.session, ctx.room, state)
        ctx.state = state

    def execute(
        self, ctx: GameContext, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        specs = {spec.name: spec for spec in ctx.ruleset.tool_specs(pack=ctx.pack)}
        spec = specs.get(tool)
        if spec is None:
            return {"ok": False, "error": f"当前规则不允许工具：{tool}"}
        try:
            validate(instance=args, schema=spec.parameters)
        except ValidationError as exc:
            return {"ok": False, "error": f"工具参数非法：{exc.message}"}

        handler = getattr(self, f"_handle_{spec.handler_key}", None)
        if handler is None:
            return {"ok": False, "error": f"未实现工具处理器：{spec.handler_key}"}
        try:
            return {"ok": True, "result": handler(ctx, args)}
        except Exception as exc:  # 工具失败返回结构化错误，不改状态
            return {"ok": False, "error": str(exc)}

    # ---- 通用工具 ----

    def _handle_roll_dice(self, ctx: GameContext, args: dict) -> dict:
        result = DiceRng(settings.dice_seed).roll(str(args.get("expr", "1d100")))
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "dice.rolled",
            "system",
            ctx.visibility or "table",
            "ai",
            None,
            {
                "expr": result.expr,
                "rolls": list(result.rolls),
                "modifier": result.modifier,
                "total": result.total,
            },
        )
        return {
            "expr": result.expr,
            "rolls": list(result.rolls),
            "modifier": result.modifier,
            "total": result.total,
        }

    def _handle_check(self, ctx: GameContext, args: dict) -> dict:
        return self._run_check(ctx, args, hidden=False)

    def _handle_coc_hidden_check(self, ctx: GameContext, args: dict) -> dict:
        """暗骰：结果只写 DM 频道，不进入玩家消息与骰子动画。"""
        return self._run_check(ctx, args, hidden=True)

    def _resolve_check_actor(
        self, ctx: GameContext, actor: Any
    ) -> tuple[Any, dict[str, Any], str]:
        """按角色名 / member_id / profile_id 选择检定角色。

        找不到时回退当前行动者，不把“模型猜错角色”升级成失败。
        """
        key = str(actor or "").strip()
        if not key:
            sheet = active_sheet(ctx.room_character)
            return ctx.room_character, sheet, str(sheet.get("name") or "")
        for member in self.repo.list_members(ctx.session, ctx.room.id):
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            name = str(sheet.get("name") or "")
            aliases = {
                str(member.id),
                str(member.profile_id or ""),
                name.lower(),
            }
            if key in aliases or key.lower() == name.lower():
                return room_character, sheet, name
        sheet = active_sheet(ctx.room_character)
        return ctx.room_character, sheet, str(sheet.get("name") or "")

    def _run_check(self, ctx: GameContext, args: dict, *, hidden: bool) -> dict:
        # 属性大小写等模型写法先归一；唯一意图可补齐缺失技能。
        args = prepare_check_args(args)
        room_character, sheet, actor_name = self._resolve_check_actor(
            ctx, args.get("actor")
        )
        resolution: dict[str, Any] = {}
        if ctx.ruleset.descriptor.id == "coc7e":
            # 不再把“技能/属性语义不匹配”直接判失败：在角色卡里召回
            # 语义相关技能，选目标值最高的可执行项；没有技能则退到属性。
            args, resolution = resolve_coc_check(sheet, args, ctx.action)
        san_before = int(
            (sheet.get("derived") or {}).get("san", sheet.get("sanity", 0)) or 0
        )
        outcome = CheckService(ctx.ruleset, ctx.pack, settings.dice_seed).resolve(
            sheet, args
        )
        payload = outcome.to_payload()
        if resolution:
            # 只在诊断/快照里说明引擎做了语义归一；不改变公开叙事。
            payload["resolution"] = {
                "skill": resolution.get("skill"),
                "attribute": resolution.get("attribute"),
                "requested": resolution.get("requested"),
                "intent": resolution.get("intent"),
            }
        intent_id = str(resolution.get("intent") or args.get("intent") or "").strip()
        if intent_id:
            # 供节点相关性判断使用：属性检定也能通过 intent 对应到技能族。
            payload["intent"] = intent_id
        # 记录本回合四态，resolve_node 用它决定分支与结局。
        state_value = payload.get("state")
        # 理智检定/暗骰是伴随代价，不参与本轮主线检定的成败判定。
        if state_value and not hidden and str(payload.get("kind") or "") != "sanity":
            ctx.check_states.append(str(state_value))

        # 检定自带的效果（如理智损失）在这里落地，并统一写 effect.applied + state.changed。
        if actor_name:
            payload["actor"] = {"name": actor_name}
        payload["check_id"] = (
            f"{ctx.room.id}:{ctx.turn_id or 'na'}:{secrets.token_hex(4)}"
        )
        payload["turn_id"] = ctx.turn_id
        payload["actor_member_id"] = str(
            getattr(room_character, "member_id", "") or ""
        )
        payload["hidden"] = bool(hidden)
        if hidden:
            # 暗骰结果玩家不可见，也不允许事后用公开工具花幸运/推骰。
            payload["luck_spend"] = None
            payload["pushable"] = False
        if outcome.effect_result and outcome.effect_result.applied:
            self.repo.update_character(
                ctx.session, room_character, outcome.effect_result.actor
            )
            self.effects.record_applied(
                ctx.session,
                ctx.room,
                outcome.effect_result.applied,
                source_type="check",
                source_id=str(payload.get("kind") or "check"),
                reason="check_effect",
            )
            # 检定效果已写回角色卡；疯狂判定必须基于最新的 SAN/生命值，
            # 不能再用检定前的旧 sheet 覆盖掉刚扣除的 SAN。
            sheet = active_sheet(room_character)

        # 暗骰只写 DM 频道：玩家消息流、骰子动画与公开事件都看不到。
        payload = self._apply_sanity_consequences(
            ctx,
            payload,
            san_before=san_before,
            room_character=room_character,
            sheet=sheet,
        )
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.hidden" if hidden else "check.resolved",
            "dm" if hidden else "table",
            "dm" if hidden else (ctx.visibility or "table"),
            "system",
            None,
            payload,
        )
        return payload

    def _latest_actor_check(
        self, ctx: GameContext, actor_character: Any, actor_name: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """找当前角色最近一次检定事件；用于事后花幸运/推骰。"""
        ctx.session.flush()
        member_id = str(getattr(actor_character, "member_id", "") or "")
        for event in reversed(self.repo.list_events(ctx.session, ctx.room.id)):
            if str(event.get("type") or "") not in {
                "check.resolved",
                "check.hidden",
                "check.pushed",
            }:
                continue
            payload = dict(event.get("payload") or {})
            payload_member = str(payload.get("actor_member_id") or "")
            if payload_member:
                if member_id and payload_member != member_id:
                    continue
            else:
                payload_name = str((payload.get("actor") or {}).get("name") or "")
                if actor_name and payload_name and payload_name != actor_name:
                    continue
            return event, payload
        raise ValueError("没有找到可补救的检定记录")

    def _check_already_resolved(self, ctx: GameContext, check_id: str) -> bool:
        """同一原始检定是否已经花过幸运或推过骰。"""
        if not check_id:
            return False
        ctx.session.flush()
        for event in self.repo.list_events(ctx.session, ctx.room.id):
            if str(event.get("type") or "") not in {
                "check.luck_spent",
                "check.pushed",
            }:
                continue
            payload = dict(event.get("payload") or {})
            if str(payload.get("original_check_id") or "") == check_id:
                return True
        return False

    @staticmethod
    def _replace_check_state(
        ctx: GameContext, original_payload: dict[str, Any], new_state: str
    ) -> None:
        """同回合补救成功/失败时同步本回合四态，供节点结算使用。"""
        if not ctx.check_states:
            return
        if str(original_payload.get("turn_id") or "") != str(ctx.turn_id or ""):
            return
        old_state = str(original_payload.get("state") or "")
        if old_state not in ctx.check_states:
            return
        for index in range(len(ctx.check_states) - 1, -1, -1):
            if ctx.check_states[index] == old_state:
                ctx.check_states[index] = new_state
                break

    def _handle_coc_spend_luck(self, ctx: GameContext, args: dict) -> dict:
        """花幸运：把最近一次失败的技能/属性检定改为常规成功。"""
        if ctx.ruleset.descriptor.id != "coc7e":
            raise ValueError("只有 CoC 规则支持花幸运")
        actor_character, sheet, actor_name = self._resolve_check_actor(
            ctx, args.get("actor")
        )
        event, payload = self._latest_actor_check(
            ctx, actor_character, actor_name
        )
        skill_filter = str(args.get("skill") or "").strip()
        if skill_filter and str(payload.get("skill") or "") != skill_filter:
            raise ValueError("最近一次检定不是该技能，不能花幸运补救")
        quote = payload.get("luck_spend")
        if not isinstance(quote, dict) or not quote.get("eligible"):
            raise ValueError(
                "最近一次检定不能花幸运：仅普通失败的技能/属性检定可补救，"
                "大失败、已成功或特殊检定不可"
            )
        check_id = str(payload.get("check_id") or f"seq:{event.get('seq')}")
        if self._check_already_resolved(ctx, check_id):
            raise ValueError("这次检定已经花过幸运或推过骰，不能重复补救")
        cost = int(quote.get("cost") or 0)
        luck_before = int(sheet.get("luck", 0) or 0)
        if cost <= 0 or luck_before < cost:
            raise ValueError(f"幸运不足：需要 {cost} 点，当前 {luck_before} 点")

        proposal = EffectProposal(
            proposal_id=new_proposal_id(),
            changes=(
                EffectChange(
                    path="luck",
                    op="add",
                    value=-cost,
                    reason="spend_luck",
                ),
            ),
            source_type="coc_spend_luck",
            source_id=check_id,
            turn_id=ctx.turn_id,
        )
        effect_result = self.effects.propose_and_apply(
            ctx.session, ctx.room, actor_character, proposal, ctx.ruleset
        )
        if effect_result.get("rejected"):
            first = effect_result["rejected"][0]
            raise ValueError(first.get("reason", "花幸运被拒绝"))
        applied = effect_result.get("applied") or []
        luck_after = (
            int(applied[0].get("after", luck_before - cost))
            if applied
            else luck_before - cost
        )
        new_roll = int(quote.get("roll") or 0) - cost
        new_degree = str(quote.get("result_degree") or "regular")
        new_state = state_from_result(new_degree, True)
        result_payload = {
            "check_id": (
                f"{ctx.room.id}:{ctx.turn_id or 'na'}:{secrets.token_hex(4)}"
            ),
            "original_check_id": check_id,
            "original_seq": event.get("seq"),
            "kind": payload.get("kind"),
            "skill": payload.get("skill"),
            "roll": new_roll,
            "original_roll": int(quote.get("roll") or 0),
            "target": int(quote.get("target") or 0),
            "difficulty": payload.get("difficulty") or "regular",
            "degree": new_degree,
            "success": True,
            "state": new_state,
            "spent": cost,
            "luck_before": luck_before,
            "luck_after": luck_after,
            "actor": {"name": actor_name},
            "actor_member_id": str(
                getattr(actor_character, "member_id", "") or ""
            ),
            "turn_id": ctx.turn_id,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.luck_spent",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            result_payload,
        )
        self._replace_check_state(ctx, payload, new_state)
        return result_payload

    def _handle_coc_push_check(self, ctx: GameContext, args: dict) -> dict:
        """推骰：用新方法重掷最近一次失败的技能检定，仅限一次。"""
        if ctx.ruleset.descriptor.id != "coc7e":
            raise ValueError("只有 CoC 规则支持推骰")
        approach = str(args.get("approach") or "").strip()
        if not approach:
            raise ValueError("推骰需要先说明新的调查方法（approach）")
        actor_character, sheet, actor_name = self._resolve_check_actor(
            ctx, args.get("actor")
        )
        event, payload = self._latest_actor_check(
            ctx, actor_character, actor_name
        )
        skill_filter = str(args.get("skill") or "").strip()
        if skill_filter and str(payload.get("skill") or "") != skill_filter:
            raise ValueError("最近一次检定不是该技能，不能推骰")
        if (
            payload.get("hidden")
            or payload.get("pushed")
            or payload.get("kind") != "skill"
            or not payload.get("pushable")
        ):
            raise ValueError(
                "最近一次检定不能推骰：仅普通失败的公开技能检定可推，"
                "大失败、已成功或特殊检定不可"
            )
        check_id = str(payload.get("check_id") or f"seq:{event.get('seq')}")
        if self._check_already_resolved(ctx, check_id):
            raise ValueError("这次检定已经花过幸运或推过骰，不能重复补救")

        check_args = {
            "kind": "skill",
            "skill": str(payload.get("skill") or ""),
            "difficulty": str(payload.get("difficulty") or "regular"),
            "bonus_dice": int(payload.get("bonus_dice") or 0),
            "penalty_dice": int(payload.get("penalty_dice") or 0),
        }
        outcome = CheckService(
            ctx.ruleset, ctx.pack, settings.dice_seed
        ).resolve(sheet, check_args)
        reroll = outcome.to_payload()
        success = bool(reroll.get("success"))
        new_state = str(
            reroll.get("state") or ("success" if success else "failure")
        )
        result_payload = {
            "check_id": (
                f"{ctx.room.id}:{ctx.turn_id or 'na'}:{secrets.token_hex(4)}"
            ),
            "original_check_id": check_id,
            "original_seq": event.get("seq"),
            "kind": "skill",
            "skill": reroll.get("skill") or payload.get("skill"),
            "roll": reroll.get("roll"),
            "target": reroll.get("target"),
            "difficulty": check_args["difficulty"],
            "degree": reroll.get("degree"),
            "success": success,
            "state": new_state,
            "pushed": True,
            "pushable": False,
            "luck_spend": None,
            "approach": approach,
            "consequence_required": not success,
            "consequence_note": (
                "推骰失败：KP 必须给出比普通失败更严重的后果"
                "（时间损失、暴露、受伤、线索恶化等）。"
                if not success
                else ""
            ),
            "actor": {"name": actor_name},
            "actor_member_id": str(
                getattr(actor_character, "member_id", "") or ""
            ),
            "turn_id": ctx.turn_id,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.pushed",
            "table",
            ctx.visibility or "table",
            "system",
            None,
            result_payload,
        )
        self._replace_check_state(ctx, payload, new_state)
        return result_payload

    def _apply_sanity_consequences(
        self,
        ctx: GameContext,
        payload: dict,
        *,
        san_before: int,
        state: dict | None = None,
        room_character: Any | None = None,
        sheet: dict[str, Any] | None = None,
    ) -> dict:
        """理智损失后的短暂/长期/永久疯狂；数据来自 coc_madness 表。"""
        if payload.get("kind") != "sanity":
            return payload
        loss = int(payload.get("loss") or 0)
        if loss <= 0:
            return payload
        room_character = room_character or ctx.room_character
        sheet = sheet or active_sheet(room_character)
        derived = sheet.get("derived") or {}
        san_after = int(derived.get("san", sheet.get("sanity", 0)) or 0)
        # 钩子等调用方已有本地 state 时必须复用，否则疯狂 flag 会被后续
        # 的整体保存覆盖。
        if state is None:
            state = self._scene_state(ctx)
        san_start = int(state.get("san_start") or san_before or 0)
        lost_total = int(state.get("san_lost_total") or 0) + loss
        state["san_start"] = san_start
        state["san_lost_total"] = lost_total
        conditions = list(sheet.get("conditions") or [])
        madness = dict(sheet.get("madness") or {})
        changed = False
        if loss >= 5 and not madness.get("temporary"):
            clock = MadnessService.current_world_clock(
                {
                    **state,
                    **{
                        "world_clock_min": (
                            state.get("world_clock_min")
                            if state.get("world_clock_min") is not None
                            else (ctx.shared_state or {}).get("world_clock_min", 0)
                        )
                    },
                }
            )
            bout = schedule_bout(
                pick_bout(f"{ctx.room.id}:{ctx.turn_id}:{loss}"), clock
            )
            madness["temporary"] = bout
            label = f"临时疯狂（{bout['name']}）"
            if label not in conditions:
                conditions.append(label)
            state["flags"] = sorted(
                {
                    *(state.get("flags") or []),
                    "temporary_insanity",
                    f"bout:{bout['id']}",
                }
            )
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "sanity.bout",
                "table",
                ctx.visibility or "table",
                "system",
                None,
                {
                    "loss": loss,
                    "bout": bout,
                    "san_before": san_before,
                    "san_after": san_after,
                },
            )
            changed = True
        threshold = max(1, int(round(san_start * 0.2))) if san_start else 0
        if threshold and lost_total >= threshold and not madness.get("indefinite"):
            long_term = pick_long_term(f"{ctx.room.id}:long:{lost_total}")
            madness["indefinite"] = long_term
            label = f"长期疯狂（{long_term['name']}）"
            if label not in conditions:
                conditions.append(label)
            state["flags"] = sorted(
                {*(state.get("flags") or []), "indefinite_insanity"}
            )
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "sanity.indefinite",
                "table",
                ctx.visibility or "table",
                "system",
                None,
                {
                    "loss_total": lost_total,
                    "threshold": threshold,
                    "madness": long_term,
                },
            )
            changed = True
        if san_after <= 0 and not madness.get("permanent"):
            madness["permanent"] = True
            if "永久疯狂" not in conditions:
                conditions.append("永久疯狂")
            state["flags"] = sorted(
                {*(state.get("flags") or []), "permanent_madness_trigger"}
            )
            changed = True
        if changed:
            sheet["conditions"] = conditions
            sheet["madness"] = madness
            self.repo.update_character(ctx.session, room_character, sheet)
            self._save_scene_state(ctx, state)
        payload["san_before"] = san_before
        payload["san_after"] = san_after
        payload["san_lost_total"] = lost_total
        payload["madness"] = madness
        return payload

    def _write_npc_trust(
        self,
        ctx: GameContext,
        npc_id: str,
        after: int,
        *,
        reason: str = "",
        flags_add: list[str] | None = None,
        flags_remove: list[str] | None = None,
        scene_state: dict | None = None,
    ) -> dict:
        """把 NPC 信任写穿到共享世界，再镜像到当前场景。

        NPC 关系属于世界状态，不属于某一次单独行动；否则玩家不归队
        或直接结束房间时，关系变化会丢失。
        """
        if not npc_id:
            return {}
        after = max(0, min(3, int(after)))
        scene_state = scene_state if scene_state is not None else self._scene_state(ctx)
        world_clock = int(
            scene_state.get("world_clock_min")
            if scene_state.get("world_clock_min") is not None
            else (ctx.shared_state or {}).get("world_clock_min", 0) or 0
        )
        scene_trust = dict(scene_state.get("npc_trust") or {})
        main_state = (
            dict(ctx.shared_state)
            if ctx.scene_id and ctx.scene_id != "main" and ctx.shared_state
            else None
        )
        before = int(
            (main_state or scene_state).get("npc_trust", {}).get(npc_id)
            or scene_trust.get(npc_id)
            or 0
        )

        seq = (
            max(
                int(scene_state.get("npc_trust_seq", 0) or 0),
                int((main_state or {}).get("npc_trust_seq", 0) or 0),
            )
            + 1
        )

        def apply(target: dict) -> None:
            trust_map = dict(target.get("npc_trust") or {})
            trust_map[npc_id] = after
            target["npc_trust"] = trust_map
            last_map = dict(target.get("npc_trust_last") or {})
            last_map[npc_id] = world_clock
            target["npc_trust_last"] = last_map
            # 世界时钟相同时，用单调递增版本号决定谁更新。
            target["npc_trust_seq"] = seq
            rev_map = dict(target.get("npc_trust_rev") or {})
            rev_map[npc_id] = seq
            target["npc_trust_rev"] = rev_map
            flags = set(target.get("flags") or [])
            for flag in flags_add or []:
                flags.add(str(flag))
            for flag in flags_remove or []:
                flags.discard(str(flag))
            target["flags"] = sorted(flags)

        apply(scene_state)
        if main_state is not None:
            apply(main_state)
            self.repo.update_state(ctx.session, ctx.room, main_state)
        self._save_scene_state(ctx, scene_state)
        # 后续工具可能通过 _scene_state 重新读取；把本地权威副本同步，
        # 避免旧 trust/flags 在下一步覆盖刚写入的关系。
        if ctx.state is not None and ctx.state is not scene_state:
            ctx.state.clear()
            ctx.state.update(scene_state)
        return {
            "npc_id": npc_id,
            "trust_before": before,
            "trust_after": after,
            "world_clock_min": world_clock,
            "reason": reason,
        }

    def _find_companion_target(
        self, ctx: GameContext, target: str
    ) -> tuple[Any, dict[str, Any], str] | None:
        """按 pregen id / member id / 角色名查找队伍成员（含 AI 同伴）。"""
        key = str(target or "").strip()
        if not key:
            return None
        for member in self.repo.list_members(ctx.session, ctx.room.id):
            if member.id == ctx.member.id:
                continue
            room_character = self.repo.get_room_character_for_member(
                ctx.session, ctx.room.id, member.id
            )
            if room_character is None:
                continue
            sheet = active_sheet(room_character)
            name = str(sheet.get("name") or "角色")
            aliases = {
                str(member.id),
                str(sheet.get("_pregen_id") or "").strip(),
                name,
                name.split("·", 1)[0].strip(),
            }
            aliases.discard("")
            if key in aliases or key.lower() == name.lower():
                return member, sheet, name
        return None

    def _handle_npc_talk(self, ctx: GameContext, args: dict) -> dict:
        """NPC 交涉：社交检定 + 信任分层，只返回当前信任层允许的信息。

        这是 CoC 守秘人契约的确定性部分：
        - 社交结果决定 trust；trust 决定能拿到哪一层 knowledge；
        - 永远不返回 ``secret``，避免模型改写或暗示泄密；
        - trust 存在房间状态 ``npc_trust``，跨回合/跨玩家共享；
        - 队伍中的真人/AI 同伴不是模组 NPC，返回同伴边界提示而不掷社交检定、
          不发放 NPC 知识或未发现线索。
        """
        npc_id = str(args.get("npc_id") or "").strip()
        npc = next(
            (
                item
                for item in (ctx.run_sheet.get("npcs") or [])
                if str(item.get("id")) == npc_id
            ),
            None,
        )
        if npc is None:
            companion = self._find_companion_target(ctx, npc_id)
            if companion is not None:
                member, sheet, name = companion
                payload = {
                    "npc_id": npc_id,
                    "npc_name": name,
                    "role": str(sheet.get("occupation") or ""),
                    "is_ai_companion": bool(member.is_ai),
                    "is_player_character": not bool(member.is_ai),
                    "companion": True,
                    "approach": str(args.get("approach") or ""),
                    "requested_approach": str(args.get("approach") or ""),
                    "auto_selected": False,
                    "skill": "",
                    "check": {
                        "kind": "companion",
                        "state": "auto",
                        "detail": "与队伍成员对话，不进行 NPC 知识分层检定",
                    },
                    "trust_before": 0,
                    "trust_after": 0,
                    "trust_label": "同伴",
                    "refused": False,
                    "betrayed": False,
                    "betrayal_triggered": False,
                    "repaired": False,
                    "withheld": False,
                    "repair_trust": 0,
                    "behavior": None,
                    "check_modifier": {},
                    "new_knowledge": [],
                    "allowed_knowledge": [],
                    "has_secret": False,
                    "note": (
                        "该目标是队伍中的同伴角色，不是模组 NPC；"
                        "不要替其决定行动、回答或透露暗线/秘密/未发现线索；"
                        "只能基于公开叙事与角色已公开信息描写其反应。"
                    ),
                }
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "npc.talk",
                    "dm",
                    "dm",
                    "ai",
                    None,
                    {
                        "npc_id": npc_id,
                        "npc_name": name,
                        "companion": True,
                        "is_ai_companion": bool(member.is_ai),
                        "approach": str(args.get("approach") or ""),
                        "outcome": "auto",
                        "turn_id": ctx.turn_id,
                    },
                    canon=False,
                )
                return payload
            raise ValueError(f"NPC 不存在：{npc_id}")

        requested_approach = str(args.get("approach") or "").strip()
        if requested_approach in SOCIAL_APPROACH_SKILLS:
            approach = requested_approach
            skill = SOCIAL_APPROACH_SKILLS[approach]
            auto_selected = False
        else:
            # LLM 没有指定 approach 时，按角色卡最高社交技能自动选择，
            # 避免所有角色都默认打 persuade。
            approach, skill, _ = best_social_approach(active_sheet(ctx.room_character))
            auto_selected = True
        policy = (
            ctx.run_sheet.get("npc_trust_policy")
            if isinstance(ctx.run_sheet.get("npc_trust_policy"), dict)
            else {}
        )
        pre_state = self._scene_state(ctx)
        trust_before_check = int((pre_state.get("npc_trust") or {}).get(npc_id) or 0)
        check_args: dict[str, Any] = {
            "kind": "skill",
            "skill": skill,
            "difficulty": str(args.get("difficulty") or "regular"),
        }
        # 关系影响社交难度：高信任奖励骰，低信任惩罚骰。
        modifiers = (
            policy.get("social_modifiers")
            if isinstance(policy.get("social_modifiers"), dict)
            else {}
        )
        high_at = int(modifiers.get("high_trust_at", 99))
        low_at = int(modifiers.get("low_trust_at", -1))
        if trust_before_check >= high_at:
            check_args["bonus_dice"] = int(modifiers.get("bonus_dice") or 1)
        elif trust_before_check <= low_at:
            check_args["penalty_dice"] = int(modifiers.get("penalty_dice") or 1)
        check_payload = self._handle_check(ctx, check_args)
        outcome = str(check_payload.get("state") or "auto")

        state = self._scene_state(ctx)
        repair_trust = int(policy.get("repair_trust") or 2)
        flags = set(state.get("flags") or [])
        betrayed_flag = f"npc_betrayed:{npc_id}"
        betrayed = betrayed_flag in flags
        before = int((state.get("npc_trust") or {}).get(npc_id) or 0)
        if outcome == "critical_success":
            after = min(3, before + 2)
        elif outcome == "success":
            after = min(3, before + 1)
        elif outcome == "critical_failure":
            after = max(0, before - 1)
        else:
            after = before
        betrayal_policy = (
            policy.get("betrayal") if isinstance(policy.get("betrayal"), dict) else {}
        )
        hostile_approaches = {
            str(item)
            for item in (betrayal_policy.get("hostile_approaches") or ["intimidate"])
        }
        betrayal_triggered = bool(
            outcome == "critical_failure"
            and betrayal_policy.get("on_critical_failure")
            and approach in hostile_approaches
        )
        if betrayal_triggered:
            after = 0
            betrayed = True
        repaired = betrayed and not betrayal_triggered and after >= repair_trust
        # 关系写穿共享世界：单独场景交谈也会立刻更新主线。
        self._write_npc_trust(
            ctx,
            npc_id,
            after,
            reason="npc_talk",
            flags_add=[betrayed_flag] if betrayal_triggered else None,
            flags_remove=[betrayed_flag] if repaired else None,
        )
        if betrayal_triggered:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "npc.betrayed",
                "dm",
                "dm",
                "system",
                None,
                {
                    "npc_id": npc_id,
                    "reason": "critical_failure",
                    "approach": approach,
                },
            )
        state = self._scene_state(ctx)
        behavior = self._apply_npc_behavior(ctx, npc, after, scene_state=state)

        # 背叛未修复前，NPC 愿意听你说话，但不会给出任何知识。
        withheld = betrayed and not repaired
        before_items = [] if withheld else knowledge_for_trust(npc, before)
        after_items = [] if withheld else knowledge_for_trust(npc, after)
        new_items = [item for item in after_items if item not in before_items]
        payload = {
            "npc_id": npc_id,
            "npc_name": npc.get("name") or npc_id,
            "role": npc.get("role", ""),
            "goal": npc.get("goal", ""),
            "attitude": npc.get("attitude", ""),
            "reluctance": list(npc.get("reluctance") or []),
            "approach": approach,
            "requested_approach": requested_approach,
            "auto_selected": auto_selected,
            "skill": skill,
            "check": check_payload,
            "trust_before": before,
            "trust_after": after,
            "trust_label": trust_label(after),
            "refused": is_failure(outcome) or withheld,
            "betrayed": betrayed,
            "betrayal_triggered": betrayal_triggered,
            "repaired": repaired,
            "withheld": withheld,
            "repair_trust": repair_trust,
            "behavior": (behavior or {}).get("behavior_id"),
            "check_modifier": {
                key: check_args[key]
                for key in ("bonus_dice", "penalty_dice")
                if key in check_args
            },
            "new_knowledge": new_items,
            "allowed_knowledge": after_items,
            # 只说明“有秘密”，不返回原文。
            "has_secret": bool(npc.get("secret")),
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "npc.talk",
            "dm",
            "dm",
            "ai",
            None,
            {
                "npc_id": npc_id,
                "approach": approach,
                "skill": skill,
                "outcome": outcome,
                "trust_before": before,
                "trust_after": after,
                "betrayed": betrayed,
                "repaired": repaired,
                "withheld": withheld,
                "new_knowledge": new_items,
                "check_modifier": {
                    key: check_args[key]
                    for key in ("bonus_dice", "penalty_dice")
                    if key in check_args
                },
                "turn_id": ctx.turn_id,
            },
            canon=True,
        )
        if repaired:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "npc.trust_repaired",
                "dm",
                "dm",
                "system",
                None,
                {"npc_id": npc_id, "trust": after, "turn_id": ctx.turn_id},
            )
        return payload

    @staticmethod
    def _npc_behavior_for(npc: dict, trust: int, policy: dict) -> dict[str, Any] | None:
        return behavior_for_trust(trust, policy)

    def _apply_npc_behavior(
        self,
        ctx: GameContext,
        npc: dict,
        trust: int,
        *,
        scene_state: dict | None = None,
    ) -> dict | None:
        """信任跨过行为阈值时，发布可被叙事使用的行为变化。"""
        state = scene_state if scene_state is not None else self._scene_state(ctx)
        policy = (
            ctx.run_sheet.get("npc_trust_policy")
            if isinstance(ctx.run_sheet.get("npc_trust_policy"), dict)
            else {}
        )
        behavior = self._npc_behavior_for(npc, trust, policy)
        npc_id = str(npc.get("id") or "")
        if not npc_id:
            return None
        behavior_map = dict(state.get("npc_behavior") or {})
        current = behavior_map.get(npc_id)
        next_id = str((behavior or {}).get("id") or "")
        behavior_changed = next_id != current
        if behavior is None:
            behavior_map.pop(npc_id, None)
        else:
            behavior_map[npc_id] = next_id
        # 行为变化时清理该 NPC 的旧行为 flag，再写入新行为 flag；
        # 同时保留通用名与 npc_id 专属名，供结局做精细条件。
        flags = set(state.get("flags") or [])
        flags -= all_behavior_flag_names(policy, npc_id)
        if behavior is not None:
            flags |= behavior_flag_names(npc_id, behavior)
        state["flags"] = sorted(flags)
        state["npc_behavior"] = behavior_map
        self._save_scene_state(ctx, state)
        if behavior is None or not behavior_changed:
            return None
        text = (
            str(behavior.get("text") or "")
            .replace("{npc}", str(npc.get("name") or npc_id))
            .replace("{trust}", trust_label(trust))
        )
        payload = {
            "npc_id": npc_id,
            "behavior_id": behavior.get("id"),
            "trust": trust,
            "text": text,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "npc.behavior",
            "dm",
            "dm",
            "system",
            None,
            payload,
        )
        if text:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "system.message",
                "table",
                ctx.visibility or "table",
                "system",
                None,
                {"text": text, "npc_behavior": npc_id},
            )
        return payload

    def _handle_npc_repair(self, ctx: GameContext, args: dict) -> dict:
        """道歉/赔偿/帮忙：数据驱动的信任修复动作。"""
        npc_id = str(args.get("npc_id") or "").strip()
        approach = str(args.get("approach") or "").strip()
        npc = next(
            (
                item
                for item in (ctx.run_sheet.get("npcs") or [])
                if str(item.get("id")) == npc_id
            ),
            None,
        )
        if npc is None:
            raise ValueError(f"NPC 不存在：{npc_id}")
        policy = (
            ctx.run_sheet.get("npc_trust_policy")
            if isinstance(ctx.run_sheet.get("npc_trust_policy"), dict)
            else {}
        )
        actions = policy.get("repair_actions") or {}
        spec = actions.get(approach) if isinstance(actions, dict) else None
        if not isinstance(spec, dict):
            raise ValueError(f"该 NPC 没有配置修复方式：{approach}")
        state = self._scene_state(ctx)
        betrayed_flag = f"npc_betrayed:{npc_id}"
        betrayed = betrayed_flag in (state.get("flags") or [])
        if spec.get("requires_betrayed") and not betrayed:
            raise ValueError("当前关系还没有破裂，不需要这样做")
        if spec.get("consume_item"):
            item_id = int(args.get("item_id") or 0)
            if not item_id:
                raise ValueError("赔偿需要指定 item_id")
            self._handle_use_item(ctx, {"item_id": item_id})
            state = self._scene_state(ctx)
        before = int((state.get("npc_trust") or {}).get(npc_id) or 0)
        after = max(0, min(3, before + int(spec.get("trust_delta") or 1)))
        repair_trust = int(policy.get("repair_trust") or 2)
        repaired = betrayed and after >= repair_trust
        written = self._write_npc_trust(
            ctx,
            npc_id,
            after,
            reason=f"npc_repair:{approach}",
            flags_remove=[betrayed_flag] if repaired else None,
            scene_state=state,
        )
        behavior = self._apply_npc_behavior(
            ctx, npc, after, scene_state=self._scene_state(ctx)
        )
        payload = {
            "npc_id": npc_id,
            "npc_name": npc.get("name") or npc_id,
            "approach": approach,
            "trust_before": written.get("trust_before", before),
            "trust_after": after,
            "repaired": repaired,
            "behavior": (behavior or {}).get("behavior_id"),
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "npc.repair",
            "dm",
            "dm",
            "system",
            None,
            payload,
        )
        if repaired:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "npc.trust_repaired",
                "dm",
                "dm",
                "system",
                None,
                {"npc_id": npc_id, "trust": after, "approach": approach},
            )
        return payload

    def _handle_effect(self, ctx: GameContext, args: dict) -> dict:
        """单字段效果工具：统一走 EffectService 的裁决与账本。"""
        field = str(args.get("field") or args.get("target") or "hp")
        value = int(args.get("delta", args.get("value", 0)))
        kind = str(args.get("effect_kind", "delta"))
        if kind in {"delta", "add"}:
            op = "add"
        elif kind == "set":
            op = "set"
        else:
            raise ValueError(f"不支持的效果类型：{kind}")
        proposal = EffectProposal(
            proposal_id=new_proposal_id(),
            changes=(
                EffectChange(
                    path=field,
                    op=op,
                    value=value,
                    reason="tool",
                ),
            ),
            source_type="llm_tool",
            source_id="effect",
            turn_id=ctx.turn_id,
        )
        result = self.effects.propose_and_apply(
            ctx.session, ctx.room, ctx.room_character, proposal, ctx.ruleset
        )
        if result.get("rejected"):
            first = result["rejected"][0]
            raise ValueError(first.get("reason", "效果被拒绝"))
        state = self._scene_state(ctx)
        conditions = self._apply_combat_conditions(
            ctx, result.get("applied") or [], state=state
        )
        if isinstance(state.get("combat"), dict) and state["combat"].get("active"):
            self._save_scene_state(ctx, state)
        if conditions:
            result["combat_conditions"] = conditions
        return result

    @staticmethod
    def _coc_sync_combatant_from_sheet(
        combatant: dict[str, Any], sheet: dict[str, Any]
    ) -> None:
        """把角色卡 HP/状态同步到战斗参与者记录。"""
        derived = sheet.get("derived") or {}
        hp = int(derived.get("hp", sheet.get("hp", 0)) or 0)
        max_hp = int(derived.get("max_hp", hp) or hp or 0)
        if max_hp > 0:
            hp = min(hp, max_hp)
        hp = max(0, hp)
        conditions = list(sheet.get("conditions") or [])
        lifecycle = str(sheet.get("lifecycle_status") or "")
        combatant["hp"] = hp
        combatant["max_hp"] = max_hp or hp
        combatant["conditions"] = conditions
        downed = (
            hp <= 0
            or "死亡" in conditions
            or "濒死" in conditions
            or "昏迷" in conditions
            or lifecycle in {"dead", "permanent_madness"}
        )
        if downed:
            if "死亡" in conditions or lifecycle == "dead":
                reason = "dead"
            elif lifecycle == "permanent_madness":
                reason = "permanent_madness"
            elif "濒死" in conditions or lifecycle == "dying":
                reason = "dying"
            elif "昏迷" in conditions or lifecycle == "unconscious":
                reason = "unconscious"
            else:
                reason = "defeated"
            combatant["defeated"] = True
            combatant["defeated_reason"] = reason
            combatant["defending"] = False
        else:
            combatant["defeated"] = False
            combatant["defeated_reason"] = ""
        # 旧角色卡把 conditions 镜像在 combat.conditions。
        combat_block = sheet.get("combat")
        if isinstance(combat_block, dict):
            combat_block["conditions"] = list(conditions)

    def _apply_combat_conditions(
        self,
        ctx: GameContext,
        applied: list[dict],
        *,
        room_character: Any | None = None,
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """CoC HP 变化后的重伤/濒死链：CON 保持意识、濒死与稳定。"""
        if ctx.ruleset.descriptor.id != "coc7e":
            return {}
        target = room_character or ctx.room_character
        hp_changes = [item for item in applied if item.get("field") == "hp"]
        if not hp_changes:
            return {}
        sheet = active_sheet(target)
        derived = dict(sheet.get("derived") or {})
        threshold = int(derived.get("major_wound_threshold") or 0)
        conditions = list(sheet.get("conditions") or [])
        combat_sheet = dict(sheet.get("combat") or {})
        changed = False
        result: dict[str, Any] = {
            "major_wound_checks": [],
            "conditions": conditions,
            "dying": bool(combat_sheet.get("dying")),
            "unconscious": bool(combat_sheet.get("unconscious")),
            "stabilized": False,
            "hp": int(derived.get("hp", 0) or 0),
        }
        for effect in hp_changes:
            before = int(effect.get("before", 0) or 0)
            after = int(effect.get("after", 0) or 0)
            damage = before - after
            if damage > 0:
                # 新受伤：本次伤势允许一次新的急救尝试。
                combat_sheet["first_aid_used"] = False
                changed = True
                if threshold and damage >= threshold and "重伤" not in conditions:
                    conditions.append("重伤")
                    changed = True
                    check_outcome = CheckService(
                        ctx.ruleset, ctx.pack, settings.dice_seed
                    ).resolve(
                        sheet,
                        {"kind": "characteristic", "skill": "con"},
                    )
                    check_payload = check_outcome.to_payload()
                    check_success = str(check_payload.get("state") or "") in {
                        "success",
                        "critical_success",
                    } or bool(check_payload.get("success"))
                    if not check_success:
                        if "昏迷" not in conditions:
                            conditions.append("昏迷")
                        combat_sheet["unconscious"] = True
                        if str(sheet.get("lifecycle_status") or "") not in {
                            "dead",
                            "dying",
                            "permanent_madness",
                        }:
                            sheet["lifecycle_status"] = "unconscious"
                        changed = True
                    check_record = {
                        "success": check_success,
                        "roll": check_payload.get("roll"),
                        "target": check_payload.get("target"),
                        "degree": check_payload.get("degree"),
                        "state": check_payload.get("state"),
                    }
                    result["major_wound_checks"].append(check_record)
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "combat.major_wound",
                        "table",
                        ctx.visibility or "table",
                        "system",
                        None,
                        {
                            "damage": damage,
                            "threshold": threshold,
                            "hp": after,
                            "name": str(sheet.get("name") or ""),
                            "consciousness_check": check_record,
                            "conditions": list(conditions),
                        },
                    )
                if after <= 0:
                    if "重伤" not in conditions:
                        conditions.append("重伤")
                        changed = True
                    if "濒死" not in conditions:
                        conditions.append("濒死")
                        changed = True
                        self.repo.append_event(
                            ctx.session,
                            ctx.room,
                            "combat.downed",
                            "table",
                            ctx.visibility or "table",
                            "system",
                            None,
                            {
                                "hp": after,
                                "name": str(sheet.get("name") or ""),
                            },
                        )
                    if "昏迷" not in conditions:
                        conditions.append("昏迷")
                        changed = True
                    combat_sheet["dying"] = True
                    combat_sheet["unconscious"] = True
                    combat_sheet["dying_loss"] = 0
                    sheet["lifecycle_status"] = "dying"
                    result["dying"] = True
                    result["unconscious"] = True
                    changed = True
            elif after > before:
                if (
                    after > 0
                    and "死亡" not in conditions
                    and "濒死" in conditions
                ):
                    conditions.remove("濒死")
                    combat_sheet["dying"] = False
                    result["stabilized"] = True
                    result["dying"] = False
                    if str(sheet.get("lifecycle_status") or "") == "dying":
                        sheet["lifecycle_status"] = "active"
                    changed = True
        result["hp"] = int((sheet.get("derived") or {}).get("hp", 0) or 0)
        result["conditions"] = conditions
        result["dying"] = bool(combat_sheet.get("dying"))
        result["unconscious"] = bool(combat_sheet.get("unconscious"))
        if changed:
            combat_sheet["conditions"] = list(conditions)
            sheet["conditions"] = conditions
            sheet["combat"] = combat_sheet
            self.repo.update_character(ctx.session, target, sheet)
        combat_state = (state or {}).get("combat")
        if isinstance(combat_state, dict) and getattr(target, "member_id", None):
            for item in (combat_state.get("combatants") or {}).values():
                if (
                    isinstance(item, dict)
                    and item.get("kind") == "pc"
                    and int(item.get("member_id") or 0) == int(target.member_id)
                ):
                    self._coc_sync_combatant_from_sheet(item, sheet)
        return result

    def _handle_propose_effect(self, ctx: GameContext, args: dict) -> dict:
        """多字段效果提议：LLM 只提议，由规则引擎裁决。"""
        proposal = proposal_from_payload(
            args,
            proposal_id=new_proposal_id(),
            turn_id=ctx.turn_id,
        )
        result = self.effects.propose_and_apply(
            ctx.session, ctx.room, ctx.room_character, proposal, ctx.ruleset
        )
        if not result.get("rejected"):
            state = self._scene_state(ctx)
            conditions = self._apply_combat_conditions(
                ctx, result.get("applied") or [], state=state
            )
            if isinstance(state.get("combat"), dict) and state["combat"].get("active"):
                self._save_scene_state(ctx, state)
            if conditions:
                result["combat_conditions"] = conditions
        return result

    def _grant_node_key_items(self, ctx: GameContext, node: dict, node_id: str) -> None:
        """节点结算时发放配置的 key_items；失败不阻塞节点推进。"""
        specs = node.get("key_items") or []
        if not isinstance(specs, list):
            return
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            try:
                self._handle_item_agent_create(
                    ctx,
                    {
                        "item_type": "key_item",
                        "target_container": "public",
                        "node_id": node_id,
                        "clue_id": spec.get("clue_id"),
                        "name": spec.get("name"),
                        "description": spec.get("description"),
                        "seed": spec.get("seed"),
                        "source_type": "key_node",
                        "source_id": node_id,
                    },
                )
            except Exception as exc:
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "item.create_failed",
                    "system",
                    "dm",
                    "system",
                    None,
                    {
                        "node_id": node_id,
                        "item_spec": spec,
                        "reason": str(exc)[:500],
                    },
                    canon=False,
                )

    def _grant_node_session_items(
        self, ctx: GameContext, node: dict, node_id: str
    ) -> None:
        """节点结算时发放配置的 session_items；失败不阻塞节点推进。

        与 key_items 的区别：session_items 是角色个人获得的消耗品，
        可以携带属性效果（例如镇静剂恢复 SAN、急救包恢复 HP），
        用于把“足以影响属性”的物件自然写进故事。
        """
        specs = node.get("session_items") or []
        if not isinstance(specs, list):
            return
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            try:
                args: dict[str, Any] = {
                    "item_type": "session_item",
                    "target_container": "personal",
                    "name": spec.get("name"),
                    "description": spec.get("description"),
                    "uses": spec.get("uses", 1),
                    "effects": spec.get("effects") or [],
                    "source_type": "key_node",
                    "source_id": node_id,
                }
                pregen_id = str(
                    spec.get("recipient_pregen_id")
                    or spec.get("owner_pregen_id")
                    or ""
                ).strip()
                if pregen_id:
                    found = self._member_with_pregen(ctx, pregen_id)
                    if found is None:
                        # 指定角色不在队伍时，个人道具不凭空发给别人。
                        self.repo.append_event(
                            ctx.session,
                            ctx.room,
                            "item.grant_skipped",
                            "dm",
                            "dm",
                            "system",
                            None,
                            {
                                "node_id": node_id,
                                "item_spec": spec,
                                "reason": "recipient_not_present",
                                "recipient_pregen_id": pregen_id,
                            },
                            canon=False,
                        )
                        continue
                    owner_member, _owner_name, _aliases = found
                    args["recipient_member_id"] = owner_member.id
                elif ctx.member.is_ai:
                    args["recipient_member_id"] = ctx.member.id
                elif ctx.member.profile_id:
                    args["recipient_profile_id"] = ctx.member.profile_id
                else:
                    continue
                self._handle_grant_item(ctx, args)
            except Exception as exc:
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "item.create_failed",
                    "system",
                    "dm",
                    "system",
                    None,
                    {
                        "node_id": node_id,
                        "item_spec": spec,
                        "reason": str(exc)[:500],
                    },
                    canon=False,
                )

    def _trigger_hook_events(
        self, ctx: GameContext, node_id: str, state: dict
    ) -> list[dict]:
        """节点结算时让角色背景钩子进入剧情（数据驱动，不写死具体故事）。"""
        sheet = active_sheet(ctx.room_character)
        fired = {str(item) for item in (state.get("hook_events_fired") or [])}
        triggered: list[dict] = []
        for event in ctx.run_sheet.get("hook_events") or []:
            if not isinstance(event, dict):
                continue
            event_id = str(event.get("id") or "")
            if not event_id or event_id in fired:
                continue
            node_ids = [
                str(item)
                for item in (event.get("node_ids") or [])
                if str(item)
            ]
            if node_ids:
                if node_id not in node_ids:
                    continue
            elif str(event.get("node_id") or "") not in {"", node_id}:
                continue
            if event.get("condition") is not None and not condition_matches(
                event.get("condition"), state, "auto"
            ):
                continue
            field = str(event.get("field") or "")
            value = str(sheet.get(field) or "").strip()
            if not field or not value:
                continue
            fired.add(event_id)
            flags = set(state.get("flags") or [])
            for flag in event.get("flags") or []:
                flags.add(str(flag))
            flags.add(f"hook:{field}")
            state["flags"] = sorted(flags)
            clue_id = str(event.get("clue_id") or "")
            if clue_id:
                known = set(state.get("clues") or [])
                if clue_id not in known:
                    known.add(clue_id)
                    state["clues"] = sorted(known)
                record_clue_participant(state, clue_id, ctx.member.profile_id)
            consequences = self._apply_hook_consequences(ctx, event, state)
            text = self._hook_event_text(event, value, state)
            status = dict(state.get("hook_status") or {})
            status.setdefault(event_id, "active")
            state["hook_status"] = status
            hook_meta = dict(state.get("hook_meta") or {})
            hook_meta[event_id] = {
                "field": field,
                "value": value,
                "text": text,
            }
            state["hook_meta"] = hook_meta
            followup = event.get("followup")
            if isinstance(followup, dict) and followup:
                # 延迟后果：优先用独立世界时钟，其次用回合数。
                # 世界时钟由后台推进，玩家不行动时时间也会走。
                after_world = followup.get("after_world_minutes")
                after_turns = followup.get("after_turns")
                if after_world is None and after_turns is None:
                    after_turns = 1
                pending = [
                    item
                    for item in (state.get("hook_pending") or [])
                    if isinstance(item, dict)
                    and item.get("id") != f"{event_id}:followup"
                ]
                pending.append(
                    {
                        "id": f"{event_id}:followup",
                        "event_id": event_id,
                        "field": field,
                        "value": value,
                        "text": str(followup.get("text") or ""),
                        "due_turn": (
                            int(state.get("turn_count", 0) or 0)
                            + max(0, int(after_turns))
                            if after_turns is not None
                            else None
                        ),
                        "due_world_clock_min": (
                            max(
                                int(state.get("world_clock_min", 0) or 0),
                                int(state.get("clock_min", 0) or 0),
                            )
                            + max(0, int(after_world))
                            if after_world is not None
                            else None
                        ),
                        "profile_id": ctx.member.profile_id,
                        "member_id": ctx.member.id,
                        "flags": list(followup.get("flags") or []),
                        "consequences": {
                            key: followup.get(key)
                            for key in (
                                "san_loss",
                                "hp_loss",
                                "npc_id",
                                "npc_trust_delta",
                            )
                            if followup.get(key) not in (None, "")
                        },
                    }
                )
                state["hook_pending"] = pending
            triggered.append(
                {
                    "id": event_id,
                    "field": field,
                    "value": value,
                    "text": text,
                    "consequences": consequences,
                }
            )
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "character.hook",
                "dm",
                "dm",
                "system",
                None,
                {
                    "event_id": event_id,
                    "node_id": node_id,
                    "field": field,
                    "value": value,
                    "text": text,
                    "flags": list(event.get("flags") or []),
                    "consequences": consequences,
                },
            )
        state["hook_events_fired"] = sorted(fired)
        return triggered

    def _hook_event_text(self, event: dict, value: str, state: dict) -> str:
        """按 NPC 当前信任选择钩子文本；没有匹配分层时使用默认文本。

        ``trust_text`` 是内容数据里的文本分层，不是流程里的固定分支：
        信任越高，同一钩子能呈现更多反应，但不会绕过 npc_talk 的秘密分层。
        """
        text = str(event.get("text") or "")
        npc_id = str(event.get("npc_id") or "").strip()
        variants = event.get("trust_text") or []
        if npc_id and isinstance(variants, list):
            trust = int((state.get("npc_trust") or {}).get(npc_id) or 0)
            eligible = [
                item
                for item in variants
                if isinstance(item, dict) and int(item.get("min_trust") or 0) <= trust
            ]
            if eligible:
                best = max(eligible, key=lambda item: int(item.get("min_trust") or 0))
                text = str(best.get("text") or text)
        return text.replace("{value}", value)

    def _roll_hook_amount(self, ctx: GameContext, expr: str) -> int:
        """把钩子配置里的数值或骰子表达式转成非负整数。

        配置错误只记录 DM 事件、不阻断节点推进：钩子是叙事增强，
        不应该因为一个写错的骰子表达式让整局卡住。
        """
        text = str(expr or "").strip()
        if not text:
            return 0
        try:
            if text.isdigit():
                return int(text)
            return max(0, DiceRng(settings.dice_seed).roll(text).total)
        except ValueError as exc:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "character.hook.invalid_effect",
                "dm",
                "dm",
                "system",
                None,
                {"expr": text, "reason": str(exc)[:300]},
            )
            return 0

    def _apply_hook_consequences(
        self, ctx: GameContext, event: dict, state: dict
    ) -> dict:
        """钩子自带的代价：理智/生命损失与 NPC 信任变化。

        与检定效果共用同一套角色卡字段，避免剧情钩子成为“只说不算”的旁白。
        """
        consequence: dict[str, Any] = {}
        sheet = active_sheet(ctx.room_character)
        derived = dict(sheet.get("derived") or {})
        changed = False

        san_loss = self._roll_hook_amount(ctx, event.get("san_loss"))
        san_before = int(derived.get("san", sheet.get("sanity", 0)) or 0)
        if san_loss:
            san_after = max(0, san_before - san_loss)
            derived["san"] = san_after
            sheet["sanity"] = san_after
            changed = True
            consequence["san"] = {
                "expr": str(event.get("san_loss") or ""),
                "loss": san_loss,
                "before": san_before,
                "after": san_after,
            }

        hp_loss = self._roll_hook_amount(ctx, event.get("hp_loss"))
        if hp_loss:
            hp_before = int(derived.get("hp", 0) or 0)
            hp_after = max(0, hp_before - hp_loss)
            derived["hp"] = hp_after
            changed = True
            consequence["hp"] = {
                "expr": str(event.get("hp_loss") or ""),
                "loss": hp_loss,
                "before": hp_before,
                "after": hp_after,
            }

        if changed:
            sheet["derived"] = derived
            self.repo.update_character(ctx.session, ctx.room_character, sheet)
        if san_loss:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": "sanity",
                    "before": int(san_before),
                    "after": int(consequence["san"]["after"]),
                    "reason": "hook_cost",
                    "hook_event_id": str(event.get("id") or ""),
                },
                canon=True,
            )
        if hp_loss:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": "hp",
                    "before": int(consequence["hp"]["before"]),
                    "after": int(consequence["hp"]["after"]),
                    "reason": "hook_cost",
                    "hook_event_id": str(event.get("id") or ""),
                },
                canon=True,
            )

        if san_loss:
            # 复用检定后的疯狂判定，保证钩子造成的理智损失不是另一种规则。
            # 必须在 SAN 已落库后调用，否则累计损失会读到旧值。
            sanity_payload = self._apply_sanity_consequences(
                ctx,
                {"kind": "sanity", "loss": san_loss, "state": "auto"},
                san_before=san_before,
                state=state,
            )
            if sanity_payload.get("madness"):
                consequence["madness"] = sanity_payload["madness"]

        npc_id = str(event.get("npc_id") or "").strip()
        trust_delta = int(event.get("npc_trust_delta") or 0)
        if npc_id and trust_delta:
            before = int((state.get("npc_trust") or {}).get(npc_id) or 0)
            after = max(0, min(3, before + trust_delta))
            written = self._write_npc_trust(
                ctx,
                npc_id,
                after,
                reason="hook_consequence",
                scene_state=state,
            )
            consequence["npc_trust"] = {
                "npc_id": npc_id,
                "before": written.get("trust_before", before),
                "after": written.get("trust_after", after),
                "delta": written.get("trust_after", after) - before,
            }
        return consequence

    # ---- 简化回合制战斗与重伤/濒死链（CoC 适配） ----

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
            rng=DiceRng(settings.dice_seed),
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
            conditions_info = self._apply_combat_conditions(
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
            rng=DiceRng(settings.dice_seed),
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
            recovery_roll = DiceRng(settings.dice_seed).roll(san_expr)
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
        if self.madness.sync_state_flags(ctx.session, ctx.room, state):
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
        if ctx.ruleset.descriptor.id != "coc7e":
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
        request_id = f"item:{ctx.turn_id or 'na'}:{secrets.token_hex(4)}"
        identity = {
            "trace_id": f"room:{ctx.room.id}:{request_id}",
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

    def _handle_condition(self, ctx: GameContext, args: dict) -> dict:
        condition = str(args.get("condition", "")).strip()
        if not condition:
            raise ValueError("缺少状态名")
        add = bool(args.get("add", True))
        sheet = active_sheet(ctx.room_character)
        conditions = list(sheet.get("conditions") or [])
        before = list(conditions)
        if add and condition not in conditions:
            conditions.append(condition)
        elif not add and condition in conditions:
            conditions.remove(condition)
        sheet["conditions"] = conditions
        # CoC 旧数据读 combat.conditions；写入时保持两处一致。
        combat = sheet.get("combat")
        if isinstance(combat, dict):
            combat["conditions"] = list(conditions)
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "state.changed",
            "table",
            "table",
            "ai",
            None,
            {
                "field": "conditions",
                "before": before,
                "after": conditions,
                "reason": "tool",
            },
        )
        return {"conditions": conditions}

    def _handle_trait_grant(self, ctx: GameContext, args: dict) -> dict:
        try:
            return self.traits.grant(
                ctx.session,
                ctx.room,
                ctx.room_character,
                args,
                ctx.ruleset,
                profile_id=ctx.member.profile_id,
                turn_id=ctx.turn_id,
                source_type=str(args.get("source_type") or "story_event"),
                source_id=str(args.get("source_id") or ""),
            )
        except TraitRejected as exc:
            raise ValueError(str(exc)) from exc

    def _handle_trait_remove(self, ctx: GameContext, args: dict) -> dict:
        trait_id = str(args.get("trait_id") or "").strip()
        if not trait_id:
            raise ValueError("缺少 trait_id")
        try:
            return self.traits.remove(
                ctx.session,
                ctx.room,
                ctx.room_character,
                trait_id,
                ctx.ruleset,
                profile_id=ctx.member.profile_id,
                turn_id=ctx.turn_id,
                reason=str(args.get("reason") or ""),
            )
        except TraitRejected as exc:
            raise ValueError(str(exc)) from exc

    def _handle_trait_expire(self, ctx: GameContext, args: dict) -> dict:
        event_id = str(args.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("缺少 event_id")
        removed = self.traits.expire_for_event(
            ctx.session,
            ctx.room,
            ctx.room_character,
            event_id,
            ctx.ruleset,
            profile_id=ctx.member.profile_id,
            turn_id=ctx.turn_id,
        )
        return {"expired": removed}

    def _handle_lifecycle(self, ctx: GameContext, args: dict) -> dict:
        """引擎裁决死亡/永久疯狂；叙事只能提议，不能直接写状态。"""
        event = str(args.get("event") or "").strip()
        sheet = active_sheet(ctx.room_character)
        derived = sheet.get("derived") or {}
        hp = int(derived.get("hp", sheet.get("hp", 0)) or 0)
        san = int(derived.get("san", sheet.get("sanity", 0)) or 0)
        state = self._scene_state(ctx)
        current = dict(state.get("lifecycle") or {})
        if current.get("status") in {"dead", "permanent_madness"}:
            return {"status": current.get("status"), "idempotent": True}

        flags = {str(flag) for flag in (state.get("flags") or [])}
        if event == "death":
            if hp > 0:
                raise ValueError(f"HP={hp}，引擎拒绝判定死亡")
            status = "dead"
            event_type = "character.died"
            flags.add("character_dead")
        elif event == "permanent_madness":
            if san > 0 and "permanent_madness_trigger" not in flags:
                raise ValueError(
                    f"SAN={san} 且没有永久疯狂触发标记，引擎拒绝判定永久疯狂"
                )
            status = "permanent_madness"
            event_type = "character.madness_permanent"
            flags.add("permanent_madness")
        else:
            raise ValueError("event 必须是 death 或 permanent_madness")

        state["lifecycle"] = {
            "status": status,
            "profile_id": ctx.member.profile_id,
            "member_id": ctx.member.id,
            "reason": str(args.get("reason") or ""),
            "turn_id": ctx.turn_id,
        }
        state["flags"] = sorted(flags)
        self._save_scene_state(ctx, state)
        sheet["lifecycle_status"] = status
        self.repo.update_character(ctx.session, ctx.room_character, sheet)
        payload = {
            "status": status,
            "profile_id": ctx.member.profile_id,
            "member_id": ctx.member.id,
            "hp": hp,
            "san": san,
            "reason": str(args.get("reason") or ""),
            "turn_id": ctx.turn_id,
        }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            event_type,
            "table",
            "table",
            "system",
            None,
            payload,
            canon=True,
        )
        return {"status": status, "idempotent": False, **payload}

    def _handle_rest(self, ctx: GameContext, args: dict) -> dict:
        rest_type = str(args.get("rest_type", "long_rest"))
        if rest_type not in {"short_rest", "long_rest"}:
            raise ValueError(f"不支持的休息类型：{rest_type}")
        sheet = active_sheet(ctx.room_character)
        result = ctx.ruleset.apply_effects(
            sheet, [Effect(kind=rest_type, target="rest", value=0)]
        )
        if result.rejected:
            raise ValueError(result.rejected[0].get("reason", "休息失败"))
        self.repo.update_character(ctx.session, ctx.room_character, result.actor)
        for effect in result.applied:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "ai",
                None,
                {
                    "field": "rest",
                    "before": effect.meta.get("before", 0),
                    "after": effect.meta.get("after", 0),
                    "reason": rest_type,
                },
            )
        return {"rest_type": rest_type}

    def _handle_record_world_change(self, ctx: GameContext, args: dict) -> dict:
        """记录叙事中已经发生的持久世界变化；不改变规则数值。"""
        description = str(args.get("description") or "").strip()
        if not description:
            raise ValueError("description 不能为空")
        if len(description) > 300:
            raise ValueError("description 过长（最多 300 字）")
        kind = str(args.get("kind") or "environment").strip()[:32]
        zone_id = normalize_world_change_zone(
            ctx.run_sheet, str(args.get("zone_id") or "").strip()
        )[:64]
        npc_id = str(args.get("npc_id") or "").strip()[:64]
        persistent = args.get("persistent")
        if persistent is None:
            persistent = True
        state = self._scene_state(ctx)
        changes = list(state.get("world_changes") or [])
        change = {
            "kind": kind,
            "description": description,
            "zone_id": zone_id,
            "npc_id": npc_id,
            "persistent": bool(persistent),
            "world_clock_min": int(
                state.get("world_clock_min")
                if state.get("world_clock_min") is not None
                else (ctx.shared_state or {}).get("world_clock_min", 0) or 0
            ),
            "turn_id": ctx.turn_id,
        }
        changes.append(change)
        state["world_changes"] = changes[-100:]
        self._save_scene_state(ctx, state)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "world.change",
            "table",
            ctx.visibility or "table",
            "ai",
            None,
            change,
        )
        return {"change": change}

    def _handle_move_token(self, ctx: GameContext, args: dict) -> dict:
        token_id = str(args.get("token_id", "player"))
        to = str(args.get("to", ""))
        if not to:
            raise ValueError("缺少目标位置")
        if ctx.visibility and ctx.visibility != "table":
            # 单独行动只移动自己的地图位置，不改变队伍共享 token。
            if not ctx.member.profile_id:
                raise ValueError("单独行动缺少玩家档案")
            shared = dict(ctx.room.state_json or {})
            positions = dict(shared.get("solo_positions") or {})
            before = positions.get(str(ctx.member.profile_id), "")
            scenes = dict(shared.get("scene_states") or {})
            scene = dict(scenes.get(ctx.scene_id) or {})
            participants = [
                int(item) for item in (scene.get("participants") or [])
            ] or [ctx.member.profile_id]
            for participant in participants:
                positions[str(participant)] = to
            shared["solo_positions"] = positions
            if ctx.scene_id and ctx.scene_id in scenes:
                scene["scene_id"] = to
                state = dict(scene.get("state") or {})
                zones = list(state.get("visible_zones") or [])
                if to not in zones:
                    zones.append(to)
                state["visible_zones"] = zones
                scene["state"] = state
                scene_map = dict(scene.get("map") or {})
                map_zones = list(scene_map.get("zones") or [])
                for zone in map_zones:
                    if zone.get("id") == to:
                        zone["visible"] = True
                scene_map["zones"] = map_zones
                tokens = list(scene_map.get("tokens") or [])
                for token in tokens:
                    token["position"] = to
                    token["visible"] = True
                scene_map["tokens"] = tokens
                scene["map"] = scene_map
                scenes[ctx.scene_id] = scene
                shared["scene_states"] = scenes
            self.repo.update_state(ctx.session, ctx.room, shared)
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "map.solo_position",
                "dm",
                "dm",
                "system",
                None,
                {"profile_id": ctx.member.profile_id, "from": before, "to": to},
            )
            return {"token_id": token_id, "from": before, "to": to, "solo": True}
        scene_json = copy.deepcopy(ctx.scene.scene_json)
        tokens = list(scene_json.get("tokens") or [])
        token = next((item for item in tokens if item["id"] == token_id), None)
        resolved_token_id = token_id
        if token is None:
            # 模型常用 member_id / profile_id 猜 token id；统一归一到
            # 队伍聚合 token，避免“token 不存在”把整轮行动打断。
            aggregate = next(
                (item for item in tokens if item.get("id") == "player"), None
            )
            if aggregate is not None:
                token = aggregate
                resolved_token_id = "player"
            else:
                # 场景没有任何玩家 token 时补一个，保证不会因数据缺失失败。
                token = {
                    "id": "player",
                    "name": "你们",
                    "position": to or "",
                    "visible": True,
                }
                tokens.append(token)
                resolved_token_id = "player"
        if not to:
            to = str(token.get("position") or "")
        before = token.get("position")
        token["position"] = to
        token["visible"] = True
        # 队伍聚合 token 移动时，历史 AI 成员 token 也一起移动；
        # 否则它们会永远留在开局区域，地图上出现旧位置的影子。
        if resolved_token_id == "player":
            for item in tokens:
                if str(item.get("id") or "").startswith(("player_", "profile_")):
                    item["position"] = to
                    item["visible"] = True
        scene_json["tokens"] = tokens
        revealed = False
        revealed_zone = None
        for zone in scene_json.get("zones", []):
            if zone["id"] == to:
                revealed = not bool(zone.get("visible", True))
                zone["visible"] = True
                revealed_zone = zone.get("name", to)
        self.repo.update_scene(ctx.session, ctx.scene, scene_json)
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "map.token_moved",
            "table",
            "table",
            "ai",
            None,
            {
                "token_id": resolved_token_id,
                "requested_token_id": token_id,
                "from": before,
                "to": to,
            },
        )
        if revealed:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "memory.highlight",
                "system",
                "dm",
                "system",
                None,
                {
                    "kind": "scene_reveal",
                    "zone_id": to,
                    "title": revealed_zone,
                    "text": f"场景揭示：{revealed_zone}",
                },
            )
        return {"token_id": resolved_token_id, "from": before, "to": to}

    def _apply_failure_effects(
        self, ctx: GameContext, state: dict, effects: dict
    ) -> None:
        """失败代价：按节点配置扣 HP/SAN 或推进时钟，不阻塞剧情。"""
        if not effects:
            return
        sheet = active_sheet(ctx.room_character)
        derived = sheet.get("derived") if isinstance(sheet.get("derived"), dict) else {}
        for field, delta in effects.items():
            if field == "clock_min":
                try:
                    state["clock_min"] = max(
                        0, int(state.get("clock_min", 0)) + int(delta)
                    )
                except (TypeError, ValueError):
                    continue
                continue
            if field not in {"hp", "sanity"}:
                continue
            try:
                delta = int(delta)
            except (TypeError, ValueError):
                continue
            derived_key = "san" if field == "sanity" else "hp"
            before = sheet.get(field)
            if before is None:
                before = derived.get(derived_key, 0)
            maximum = sheet.get(f"max_{field}")
            if maximum is None:
                maximum = derived.get(f"max_{derived_key}", before)
            after = max(0, min(int(maximum), int(before) + delta))
            sheet[field] = after
            derived[derived_key] = after
            if derived:
                sheet["derived"] = derived
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": field,
                    "before": int(before),
                    "after": after,
                    "reason": "failure_cost",
                },
                canon=True,
            )
        self.repo.update_character(ctx.session, ctx.room_character, sheet)

    def _handle_open_secret_thread(self, ctx: GameContext, args: dict) -> dict:
        """主 GM 静默开启暗线线程；立即返回，不阻塞公开回合。"""
        return self.secret_threads.open_thread(ctx.session, ctx.room, ctx.member, args)

    def _handle_send_gm_message(self, ctx: GameContext, args: dict) -> dict:
        """GM 密语：只发给当前玩家，确定性隔离在事件可见性层。

        带 ``options`` 时升级为暗线线程：玩家可以在私聊频道做结构化决定，
        deadline 到达后按建议默认结算。只通知/给线索时不要带 options。
        """
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("密语不能为空")
        profile_id = ctx.member.profile_id
        if profile_id is None:
            raise ValueError("AI 成员没有玩家 GM 频道")
        options = [
            str(item).strip()
            for item in (args.get("options") or [])
            if str(item).strip()
        ]
        if options:
            state = self._scene_state(ctx)
            opened = self.secret_threads.open_thread(
                ctx.session,
                ctx.room,
                ctx.member,
                {
                    "reason": text,
                    "public_summary": str(
                        args.get("public_summary")
                        or "该角色在私人频道收到一个需要决定的事件"
                    ),
                    "options": options,
                    "suggested": args.get("suggested"),
                    "deadline_node_id": str(
                        args.get("deadline_node_id")
                        or state.get("current_node_id")
                        or ""
                    ),
                },
            )
            if opened.get("opened"):
                return {
                    "sent": True,
                    "opened": True,
                    "thread_id": opened.get("thread_id"),
                    "options": opened.get("options"),
                    "suggested": opened.get("suggested"),
                }
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "gm.message",
            f"gm:{profile_id}",
            f"player:{profile_id}",
            "ai",
            None,
            {
                "text": text,
                "secret": bool(args.get("secret", False)),
                "from": "ai_gm",
                "target_profile_id": profile_id,
            },
            canon=True,
        )
        return {"sent": True, "profile_id": profile_id}

    def _handle_send_gm_note(self, ctx: GameContext, args: dict) -> dict:
        """AI 辅助真人 GM：只写房主可见的 gm_assist 频道。"""
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("提示不能为空")
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "gm.note",
            "gm_assist",
            "dm",
            "ai",
            None,
            {"text": text, "from": "ai_assist_gm"},
            canon=True,
        )
        return {"sent": True}

    def _handle_ask_player(self, ctx: GameContext, args: dict) -> dict:
        """次要节点：AI 不确定时向当前玩家提问，等待玩家做决定。"""
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("问题不能为空")
        options = [
            str(option).strip()
            for option in (args.get("options") or [])
            if str(option).strip()
        ]
        question_id = secrets.token_hex(4)
        asked_at = utcnow().isoformat()
        state = self._scene_state(ctx)
        state["pending_question"] = {
            "id": question_id,
            "question": question,
            "options": options,
            "member_id": ctx.member.id,
            # 用于计算“展示 → 作答”耗时；只在本局状态里，不进入公开事件。
            "asked_at": asked_at,
            "node_id": str(state.get("current_node_id") or ""),
            # 与触发它的玩家行动共享 turn_id。
            "turn_id": ctx.turn_id,
        }
        self._save_scene_state(ctx, state)
        payload = {
            "question_id": question_id,
            "question": question,
            "options": options,
            "member_id": ctx.member.id,
            "asked_at": asked_at,
            "turn_id": ctx.turn_id,
        }
        # 选项展示也是调试 Agent 的关键节点：记录题目、选项和所属回合。
        self.analytics.record_interaction(
            ctx.session,
            ctx.room,
            profile_id=ctx.member.profile_id,
            input_type="question_prompt",
            options=options,
            source_id=question_id,
            node_id=str(state.get("current_node_id") or ""),
            turn_id=ctx.turn_id,
        )
        visibility = (
            f"player:{ctx.member.profile_id}" if ctx.member.profile_id else "dm"
        )
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "question.asked",
            "dm",
            visibility,
            "ai",
            None,
            payload,
            canon=True,
        )
        return {
            "question_id": question_id,
            "question": question,
            "options": options,
        }

    def _locked_world_clock_base(
        self, ctx: GameContext, state: dict[str, Any]
    ) -> int:
        """同一事务内先锁房间行，合并后台 worker/本地已发生的世界时钟增量。"""
        latest_room = None
        if ctx.session is not None and getattr(ctx.room, "id", None) is not None:
            latest_room = ctx.session.scalar(
                select(Room).where(Room.id == ctx.room.id).with_for_update()
            )
        base = int(state.get("world_clock_min", 0) or 0)
        if latest_room is not None:
            latest_state = dict(latest_room.state_json or {})
            base = max(
                base, int(latest_state.get("world_clock_min", 0) or 0)
            )
            for key in ("world_clock_last_tick_at", "world_events_fired"):
                if key in latest_state:
                    state[key] = latest_state[key]
        return base

    def _advance_pacing_clock(
        self, ctx: GameContext, state: dict[str, Any], node_id: str
    ) -> int:
        """按节点/拍数推进世界时钟；规则来自 run_sheet.pacing，代码不写死数值。"""
        pacing = ctx.run_sheet.get("pacing")
        if not isinstance(pacing, dict):
            return 0
        node_minutes = pacing.get("node_world_minutes")
        minutes = 0
        if isinstance(node_minutes, dict) and node_minutes.get(node_id) is not None:
            minutes = int(node_minutes.get(node_id) or 0)
        if not minutes:
            minutes = int(pacing.get("beat_world_minutes") or 0)
        if minutes <= 0:
            return 0
        before = self._locked_world_clock_base(ctx, state)
        after = before + minutes
        state["world_clock_min"] = after
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "state.changed",
            "table",
            "table",
            "system",
            None,
            {
                "field": "world_clock_min",
                "before": before,
                "after": after,
                "reason": "pacing_beat",
                # 玩家可见事件不暴露内部关键节点 id。
                "turn_id": ctx.turn_id,
            },
            canon=True,
        )
        self.madness.expire_for_room(ctx.session, ctx.room, state)
        return minutes

    def _apply_critical_failure_penalty(
        self,
        ctx: GameContext,
        state: dict[str, Any],
        node_id: str,
        node: dict[str, Any],
    ) -> dict[str, Any]:
        """大失败的确定性反作用：额外世界时间推进 + 数据驱动的失败标记。"""
        configured = node.get("critical_failure_world_minutes")
        minutes = max(
            0,
            int(
                configured
                if configured is not None
                else settings.coc_critical_failure_world_minutes
            ),
        )
        before = self._locked_world_clock_base(ctx, state)
        after = before + minutes
        if minutes:
            state["world_clock_min"] = after
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": "world_clock_min",
                    "before": before,
                    "after": after,
                    "reason": "critical_failure_cost",
                    # 玩家可见事件不暴露内部关键节点 id。
                    "turn_id": ctx.turn_id,
                },
                canon=True,
            )
            self.madness.expire_for_room(ctx.session, ctx.room, state)
        added_flags: list[str] = []
        flags = set(state.get("flags") or [])
        for flag in node.get("critical_failure_flags") or []:
            text = str(flag or "").strip()
            if text:
                flags.add(text)
                added_flags.append(text)
        state["flags"] = sorted(flags)
        return {
            "world_minutes": minutes,
            "world_before": before,
            "world_after": after,
            "flags": added_flags,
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
    ) -> dict[str, Any] | None:
        """物化一次动态分支（分支 Agent 生成节点序列或单节点兜底），返回首个节点信息。"""
        result_payload: dict[str, Any] | None = None
        # 运行期受控动态分支：分支 Agent 按上下文生成 1..N 个临时节点，
        # 主线主持挂起保留状态；分支结束回到 return_to 后恢复主线。
        current_active = active_branch(state)
        source_is_branch = is_dynamic_node(node)
        source_depth = int(((node.get("dynamic") or {}).get("branch_depth") or 0))
        branch_depth = (source_depth + 1) if current_active else 1
        max_depth = max(1, int(settings.story_dynamic_branch_max_depth or 1))
        existing_dynamic_count = len(
            [
                item
                for item in (ctx.run_sheet.get("key_nodes") or [])
                if isinstance(item, dict) and is_dynamic_node(item)
            ]
        )
        remaining_total = max(
            0, int(settings.story_dynamic_node_max or 0) - existing_dynamic_count
        )
        max_rooms = max(0, int(settings.story_dynamic_branch_max_rooms or 0))
        rejection_reason = ""
        if int(settings.story_dynamic_node_max or 0) >= 0 and remaining_total <= 0:
            rejection_reason = "invalid_or_limit"
        elif source_is_branch and current_active and branch_depth > max_depth:
            rejection_reason = "branch_depth_limit"
        elif not current_active and branch_room_count(state) >= max_rooms:
            rejection_reason = "branch_room_limit"
        elif (
            current_active
            and int(settings.story_dynamic_branch_token_budget or 0) > 0
            and int(current_active.get("tokens_used") or 0)
            >= int(settings.story_dynamic_branch_token_budget or 0)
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
            if return_node is None or is_dynamic_node(return_node):
                return_target = node_id
                branch_original_link = None
            else:
                branch_original_link = original_link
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
                if current_active
                else allocate_branch_id(state, node_id)
            )
            anchor_node_id = (
                str(current_active.get("anchor_node_id") or node_id)
                if current_active
                else node_id
            )
            plan_source = "fallback_single_node"
            plan_nodes: list[dict[str, Any]] = []
            plan_tokens = 0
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
                    )
                    plan_nodes = list(plan.get("nodes") or [])[:max_plan_nodes]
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
                except Exception:
                    plan_nodes = []
            if not plan_nodes:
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
                state["dynamic_nodes_created"] = created[-10:]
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
                    max_nodes=int(settings.story_dynamic_branch_max_nodes or 3),
                    max_turns=int(settings.story_dynamic_branch_max_turns or 5),
                    tokens_used=plan_tokens,
                )
                result_payload = {
                    "next": str(dynamic_node.get("id") or ""),
                    "branch_id": str(branch_id),
                    "depth": int(branch_depth),
                    "nodes": branch_nodes,
                    "source": plan_source,
                }
                if not current_active:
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
                                item.get("links") or [{}]
                            )[0].get("to"),
                            "title": item.get("title"),
                            "summary": item.get("summary"),
                            "branch_id": branch_id,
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


    def _handle_resolve_node(self, ctx: GameContext, args: dict) -> dict:
        node_id = str(args.get("node_id", ""))
        state = self._scene_state(ctx)
        current_node_id = state.get("current_node_id")
        if current_node_id and node_id != current_node_id:
            raise ValueError(f"只能结算当前节点：{current_node_id}")
        nodes = ctx.run_sheet.get("key_nodes", [])
        node = next((item for item in nodes if item["id"] == node_id), None)
        if node is None:
            raise ValueError(f"节点不存在：{node_id}")
        if bool(args.get("branch_only")):
            branch_proposal = args.get("dynamic_node")
            if not isinstance(branch_proposal, dict) or not branch_proposal:
                raise ValueError("branch_only 需要 dynamic_node 提议")
            state = self._scene_state(ctx)
            branch_result = self._materialize_dynamic_branch(
                ctx,
                state,
                node,
                node_id,
                ctx.action,
                branch_proposal,
                select_next_link(node, state, "pending", ctx.action),
            )
            if not branch_result or not branch_result.get("next"):
                raise ValueError("无法进入动态分支")
            state["current_node_id"] = branch_result["next"]
            state.pop("pending_hint", None)
            self._save_scene_state(ctx, state)
            return {
                "node_id": node_id,
                "next": branch_result["next"],
                "outcome": "pending",
                "branch_only": True,
                "branch_id": branch_result.get("branch_id"),
            }

        # 真实检定结果优先；LLM 规划阶段传入的 pending 只作为兜底。
        outcome = resolve_outcome(
            requested=args.get("outcome"), check_states=ctx.check_states
        )
        # 终局节点：玩家显式选择（界面/API/规划器）优先；文本推断只在无歧义时生效。
        action = ctx.action
        terminal_choices = (
            available_ending_choices(ctx.run_sheet, state)
            if not node.get("links")
            else []
        )
        requested_choice = str(ctx.choice or args.get("choice") or "").strip()
        auto_default = requested_choice == "__auto__"
        explicit_choice = "" if auto_default else requested_choice
        if explicit_choice and terminal_choices:
            valid_choice_ids = {str(item.get("choice")) for item in terminal_choices}
            if explicit_choice not in valid_choice_ids:
                explicit_choice = ""
        inferred_choice = (
            None
            if explicit_choice or auto_default
            else infer_ending_choice(ctx.run_sheet, state, action)
        )
        choice = explicit_choice or inferred_choice
        if choice and terminal_choices:
            valid_choice_ids = {str(item.get("choice")) for item in terminal_choices}
            if choice not in valid_choice_ids:
                choice = None
        # P2 语义拆分：choice 记录“选了哪条路线 + 来源”，与检定结果分开。
        if auto_default:
            choice_source = "auto_default"
        elif choice and choice == explicit_choice:
            choice_source = "explicit"
        elif choice and choice == inferred_choice:
            choice_source = "inferred"
        else:
            choice_source = "none"
        beats_required = max(1, int(node.get("beats_required") or 1))
        node_beats = dict(state.get("node_beats") or {})
        beats_done = int(node_beats.get(node_id, 0) or 0)

        # 终局节点在玩家做出明确选择前不得自动收束；即使检定失败也停在抉择前。
        # 等待选择期间每回合必须有新信息或代价，且不重复下发完整选项列表。
        if terminal_choices and not choice and not auto_default:
            wait_state = dict(state.get("terminal_wait_state") or {})
            previous_wait = wait_state.get(node_id)
            previous_wait = (
                previous_wait if isinstance(previous_wait, dict) else {}
            )
            wait_index = int(previous_wait.get("count", 0) or 0) + 1
            previous_signature = str(
                previous_wait.get("choice_signature", "") or ""
            )
            wait_updates: list[dict[str, Any]] = []
            progressed_beats = False
            if beats_required > 1 and beats_done < beats_required:
                beats_done = beats_required
                node_beats[node_id] = beats_done
                state["node_beats"] = node_beats
                progressed_beats = True
                wait_updates.append(
                    {
                        "kind": "beats_completed",
                        "beats_done": beats_done,
                        "beats_required": beats_required,
                    }
                )
            discovered_on_wait = self._reveal_node_clues(
                ctx, node, node_id, state, outcome, source="node_beat"
            )
            new_clue_ids = [
                str(item["clue"].get("id")) for item in discovered_on_wait
            ]
            if new_clue_ids:
                wait_updates.append(
                    {"kind": "clue", "clue_ids": new_clue_ids}
                )
            wait_consequence: dict[str, Any] | None = None
            if not new_clue_ids and not progressed_beats:
                # 玩家迟迟不选择时，世界继续施压：用确定性的时间推进与
                # 叙事提示保证每个等待回合都有新的变化/代价可写。
                before_clock = int(state.get("clock_min", 0) or 0)
                state["clock_min"] = before_clock + 1
                pressure_count = (
                    int(state.get("terminal_wait_pressure", 0) or 0) + 1
                )
                state["terminal_wait_pressure"] = pressure_count
                wait_consequence = {
                    "kind": "time_pressure",
                    "node_id": node_id,
                    "clock_before": before_clock,
                    "clock_after": int(state["clock_min"]),
                    "clock_min_delta": 1,
                    "pressure": pressure_count,
                    "narrative_hint": (
                        "等待终局抉择期间局势继续收紧：本轮必须写出一个新的可见变化或代价"
                        "（环境、NPC、时间或危险逼近），不要重复罗列终局选项，"
                        "也不要只说“请做决定”。"
                    ),
                }
                wait_updates.append(
                    {
                        "kind": "time_pressure",
                        "clock_min_delta": 1,
                        "pressure": pressure_count,
                    }
                )
            if outcome == "critical_failure":
                penalty = self._apply_critical_failure_penalty(
                    ctx, state, node_id, node
                )
                if wait_consequence is None:
                    wait_consequence = {
                        "kind": "critical_failure",
                        "node_id": node_id,
                        "outcome": outcome,
                        **penalty,
                        "narrative_hint": (
                            "大失败带来实际反作用：设备/环境受损、时间推进并造成代价；"
                            "叙事不得清晰透露本轮未获得的线索或关键名字。"
                        ),
                    }
                else:
                    wait_consequence["critical_failure"] = penalty
                wait_updates.append(
                    {"kind": "critical_failure", "outcome": outcome}
                )
            # 选项在发现线索/代价结算之后再计算，保证本轮新解锁的路线
            # 能进入摘要，并避免下一轮被误判为“选项变化”。
            options = ending_choice_options(ctx.run_sheet, state)
            choice_signature = "|".join(
                f"{item.get('choice','')}:{int(bool(item.get('available')))}:"
                f"{item.get('ending_id','')}"
                for item in options
            )
            options_changed = (
                wait_index == 1 or choice_signature != previous_signature
            )
            wait_state[node_id] = {
                "count": wait_index,
                "choice_signature": choice_signature,
                "last_outcome": outcome,
            }
            state["terminal_wait_state"] = wait_state
            self._save_scene_state(ctx, state)
            if isinstance(wait_consequence, dict) and wait_consequence.get(
                "kind"
            ) == "time_pressure":
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "state.changed",
                    "table",
                    ctx.visibility or "table",
                    "system",
                    None,
                    {
                        "field": "clock_min",
                        "before": wait_consequence.get("clock_before"),
                        "after": wait_consequence.get("clock_after"),
                        "reason": "terminal_wait_pressure",
                        "node_id": node_id,
                        "turn_id": ctx.turn_id,
                    },
                    canon=False,
                )
            terminal_wait = {
                "wait_index": wait_index,
                "options_changed": options_changed,
                "new_info": wait_updates,
                "consequence": wait_consequence,
                "clues_gained": new_clue_ids,
                "beats_done": beats_done,
                "beats_required": beats_required,
            }
            event_payload: dict[str, Any] = {
                "node_id": node_id,
                "outcome": outcome,
                "ending_choices": options if options_changed else [],
                "ending_choices_changed": options_changed,
                "ending_choices_summary": {
                    "available": [
                        {
                            "choice": item.get("choice"),
                            "label": item.get("label"),
                            "ending_id": item.get("ending_id"),
                        }
                        for item in options
                        if item.get("available")
                    ],
                    "total": len(options),
                },
                "terminal_wait": terminal_wait,
                "turn_id": ctx.turn_id,
            }
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "node.choice_required",
                "dm",
                "dm",
                "system",
                None,
                event_payload,
                canon=False,
            )
            return {
                "node_id": node_id,
                "next": None,
                "outcome": outcome,
                "partial": True,
                "needs_choice": True,
                "beats_done": beats_done,
                "beats_required": beats_required,
                # 完整选项只在首次进入或可用性变化时下发；重复等待只给摘要。
                "ending_choices": options if options_changed else [],
                "ending_choices_changed": options_changed,
                "ending_choices_available": [
                    str(item.get("choice"))
                    for item in options
                    if item.get("available")
                ],
                "terminal_wait": terminal_wait,
                "wait_index": wait_index,
                "new_info": wait_updates,
                "consequence": wait_consequence,
                "clues_gained": new_clue_ids,
                "hook_events": [],
                "note": (
                    "终局节点需要玩家明确选择结局路线后才能收束；"
                    f"当前为第 {wait_index} 次等待选择。"
                ),
            }

        # 多拍场景：一个关键节点需要多次有效行动才能结算。
        # 首次/中间调用只推进一拍；检定失败不揭示线索，大成功额外多给细节。
        if (
            beats_required > 1
            and beats_done + 1 < beats_required
            and not explicit_choice
            and not auto_default
        ):
            beats_done += 1
            node_beats[node_id] = beats_done
            state["node_beats"] = node_beats
            discovered = self._reveal_node_clues(
                ctx, node, node_id, state, outcome, source="node_beat"
            )
            critical_consequence: dict[str, Any] | None = None
            if outcome == "critical_failure":
                effects = node.get("critical_failure_effects") or {}
                self._apply_failure_effects(ctx, state, effects)
                penalty = self._apply_critical_failure_penalty(
                    ctx, state, node_id, node
                )
                critical_consequence = {
                    "mode": "critical_failure",
                    "kind": "effects",
                    "node_id": node_id,
                    "outcome": outcome,
                    "effects": effects,
                    **penalty,
                    "narrative_hint": (
                        "大失败带来实际反作用：设备/环境受损、时间推进并造成代价；"
                        "叙事不得清晰透露本轮未获得的线索或关键名字。"
                    ),
                }
            partial_hooks = self._trigger_hook_events(ctx, node_id, state)
            self._advance_pacing_clock(ctx, state, node_id)
            pending_dynamic = args.get("dynamic_node")
            if isinstance(pending_dynamic, dict) and pending_dynamic:
                # 多拍节点尚未完成时，先记住 LLM 的 dynamic_node 提议，
                # 等节点真正结算时再物化，避免提议在中间拍被静默丢弃。
                state["pending_dynamic_node"] = {
                    "source_node_id": node_id,
                    "payload": copy.deepcopy(pending_dynamic),
                }
            self._save_scene_state(ctx, state)
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "node.beat",
                "dm",
                "dm",
                "system",
                None,
                {
                    "node_id": node_id,
                    "outcome": outcome,
                    "beats_done": beats_done,
                    "beats_required": beats_required,
                    "clues_gained": [
                        str(item["clue"].get("id")) for item in discovered
                    ],
                    "turn_id": ctx.turn_id,
                },
                canon=True,
            )
            return {
                "node_id": node_id,
                "next": None,
                "outcome": outcome,
                "partial": True,
                "beats_done": beats_done,
                "beats_required": beats_required,
                "hook_events": partial_hooks,
                "failure_consequence": critical_consequence,
                "clues_gained": [
                    str(item["clue"].get("id")) for item in discovered
                ],
            }
        # 节点完成：清掉该节点的多拍计数，避免后续节点复用旧进度。
        if node_id in node_beats:
            node_beats.pop(node_id, None)
            state["node_beats"] = node_beats

        record_resolution(state, node, outcome)
        self._advance_pacing_clock(ctx, state, node_id)
        hook_events = self._trigger_hook_events(ctx, node_id, state)
        # recovery 节点结算后关闭 source 的临时绕行边，避免同一处反复无条件绕行。
        if is_recovery_node(node):
            consume_recovery_availability(state, node)
        # 成功才发放核心线索；失败/大失败不泄露线索；大成功按数量/细节多透露。
        discovered_clues = self._reveal_node_clues(
            ctx, node, node_id, state, outcome, source="node_resolution"
        )
        # v4 D3：显式伏笔生命周期（plant/advance/reveal）与超期检查。
        foreshadow_events = apply_foreshadow_ops(ctx.run_sheet, state, node_id)
        foreshadow_events += check_foreshadow_overdue(
            ctx.run_sheet, state, node_id
        )
        for item in foreshadow_events:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                str(item.get("type") or "foreshadow.updated"),
                "dm",
                "dm",
                "system",
                None,
                {**item.get("payload", {}), "turn_id": ctx.turn_id},
                canon=item.get("type") == "foreshadow.paid_off",
            )

        # 记录参与该节点的角色，供公共关键道具做“相关角色”可见性。
        record_node_participant(state, node_id, ctx.member.profile_id)
        # 关键节点伴生道具与可消耗道具：大失败时出现道具风险，不发放。
        if outcome != "critical_failure":
            self._grant_node_key_items(ctx, node, node_id)
            self._grant_node_session_items(ctx, node, node_id)
        else:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "item.critical_failure_risk",
                "dm",
                "dm",
                "system",
                None,
                {"node_id": node_id, "reason": "critical_failure"},
                canon=False,
            )
        # 节点事件解除 until_event:<node_id> 特质；失败不回滚节点推进。
        expired_traits: list[dict[str, Any]] = []
        try:
            expired_traits = self.traits.expire_for_event(
                ctx.session,
                ctx.room,
                ctx.room_character,
                node_id,
                ctx.ruleset,
                profile_id=ctx.member.profile_id,
                turn_id=ctx.turn_id,
            )
        except TraitRejected:
            expired_traits = []

        failure_consequence: dict[str, Any] | None = None
        if is_failure(outcome):
            if outcome == "critical_failure" and isinstance(
                node.get("critical_failure_effects"), dict
            ):
                effects = node.get("critical_failure_effects") or {}
            else:
                effects = node.get("failure_effects") or {}
            self._apply_failure_effects(ctx, state, effects)
            if effects:
                # 节点已配置资源代价：只回传摘要，供叙事与快照对齐。
                failure_consequence = {
                    "mode": "configured",
                    "kind": "effects",
                    "node_id": node_id,
                    "outcome": outcome,
                    "effects": effects,
                }
            elif settings.coc_failure_forward_enabled:
                # 没有配置资源代价时用时间/压力兜底：按失败等级、场景压力
                # 与节点覆写计算时间，不再统一 +10 分钟。
                pressure = scene_pressure_for(
                    node, ctx.run_sheet.get("scene"), state
                )
                minutes = failure_forward_clock_minutes(
                    node,
                    outcome=outcome,
                    pressure=pressure,
                    base_clock_min=settings.coc_failure_clock_min,
                    low_clock_min=settings.coc_failure_low_clock_min,
                    high_clock_min=settings.coc_failure_high_clock_min,
                    critical_multiplier=settings.coc_critical_failure_clock_multiplier,
                )
                failure_consequence = apply_failure_forward(
                    state,
                    ruleset_id=ctx.ruleset.descriptor.id,
                    node_id=node_id,
                    outcome=outcome,
                    clock_min=minutes,
                    pressure=pressure,
                )
            if outcome == "critical_failure":
                penalty = self._apply_critical_failure_penalty(
                    ctx, state, node_id, node
                )
                critical_hint = (
                    "大失败带来实际反作用：设备/环境受损、时间推进并造成代价；"
                    "叙事不得清晰透露本轮未获得的线索或关键名字。"
                )
                if isinstance(failure_consequence, dict):
                    failure_consequence["critical_failure"] = penalty
                    existing_hint = str(
                        failure_consequence.get("narrative_hint") or ""
                    ).strip()
                    failure_consequence["narrative_hint"] = (
                        f"{existing_hint} {critical_hint}".strip()
                    )
                else:
                    failure_consequence = {
                        "mode": "critical_failure",
                        "node_id": node_id,
                        "outcome": outcome,
                        **penalty,
                        "narrative_hint": critical_hint,
                    }
            if (
                isinstance(failure_consequence, dict)
                and "clock_min" in failure_consequence
                and "clock_before" in failure_consequence
            ):
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "keeper.failure_forward",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "node_id": node_id,
                        "outcome": outcome,
                        "clock_min": failure_consequence["clock_min"],
                        "clock_before": failure_consequence["clock_before"],
                        "clock_after": failure_consequence["clock_after"],
                        "pressure": failure_consequence["pressure"],
                        "failure_level": failure_consequence.get(
                            "failure_level", outcome
                        ),
                        "pressure_level": failure_consequence.get(
                            "pressure_level", ""
                        ),
                        "turn_id": ctx.turn_id,
                    },
                    canon=True,
                )
                self.repo.append_event(
                    ctx.session,
                    ctx.room,
                    "state.changed",
                    "table",
                    "table",
                    "system",
                    None,
                    {
                        "field": "clock_min",
                        "before": failure_consequence["clock_before"],
                        "after": failure_consequence["clock_after"],
                        "reason": "keeper_failure_forward",
                    },
                    canon=True,
                )

        link = select_next_link(node, state, outcome, action)
        original_link = link
        dynamic_node: dict[str, Any] | None = None
        dynamic_proposal = args.get("dynamic_node")
        pending_dynamic = state.get("pending_dynamic_node")
        if (
            not (isinstance(dynamic_proposal, dict) and dynamic_proposal)
            and isinstance(pending_dynamic, dict)
            and str(pending_dynamic.get("source_node_id") or "") == node_id
        ):
            dynamic_proposal = pending_dynamic.get("payload")
        if isinstance(pending_dynamic, dict) and str(
            pending_dynamic.get("source_node_id") or ""
        ) == node_id:
            # 节点最终结算时只消费一次 pending 提议。
            state.pop("pending_dynamic_node", None)
        if isinstance(dynamic_proposal, dict) and dynamic_proposal:
            branch_result = self._materialize_dynamic_branch(
                ctx,
                state,
                node,
                node_id,
                action,
                dynamic_proposal,
                original_link,
            )
            if branch_result and branch_result.get("next"):
                branch_nodes = list(branch_result.get("nodes") or [])
                dynamic_node = branch_nodes[0] if branch_nodes else None
                link = {"to": branch_result["next"], "kind": "dynamic"}
        replan: dict[str, Any] = {}
        if link is None:
            # 正常路径全部不可用：只有“提示耗尽/重复失败”后才恢复。
            eligible, replan_reason = replan_eligible(
                state, node_id, settings.guide_replan_threshold
            )
            if eligible:
                recovery = choose_recovery_link(
                    ctx.run_sheet, node, state, outcome, action
                )
                if recovery is not None:
                    recovery_node = None
                    recovery_sheet: dict[str, Any] | None = None
                    if settings.recovery_enabled:
                        # 在深拷贝上物化：SQLAlchemy 不会感知 JSON 列的原地修改，
                        # 必须让旧对象保持未变，整体赋值才能落库。
                        recovery_sheet = copy.deepcopy(ctx.run_sheet)
                        recovery_node = materialize_recovery_node(
                            recovery_sheet,
                            node,
                            recovery,
                            reason=replan_reason,
                            clock_min=settings.recovery_clock_min,
                            max_nodes=settings.recovery_max_nodes,
                            turn_id=ctx.turn_id,
                        )
                    if recovery_node is not None and recovery_sheet is not None:
                        ctx.run_sheet = recovery_sheet
                        source_recovery_node = next(
                            (
                                item
                                for item in recovery_sheet.get("key_nodes", [])
                                if isinstance(item, dict)
                                and item.get("id") == node_id
                            ),
                            {},
                        )
                        added_recovery_link = next(
                            (
                                item
                                for item in (
                                    source_recovery_node.get("links") or []
                                )
                                if isinstance(item, dict)
                                and item.get("to") == recovery_node.get("id")
                            ),
                            {
                                "to": recovery_node.get("id"),
                                "kind": "recovery",
                            },
                        )
                        record_runtime_node(
                            state,
                            kind="recovery",
                            node=recovery_node,
                            source_id=str(node_id),
                            link=added_recovery_link,
                        )
                        cost_result = apply_recovery_cost(state, recovery_node)
                        link = {
                            "to": recovery_node["id"],
                            "kind": "recovery",
                        }
                        replan = {
                            "triggered": True,
                            "mode": "recovery_node",
                            "recovery_node_id": recovery_node["id"],
                            "source_node_id": node_id,
                            "target_node_id": recovery["to"],
                            "reason": replan_reason,
                            "condition_met": recovery.get("condition_met"),
                            "link_kind": recovery.get("kind"),
                            "cost": cost_result,
                        }
                        self.repo.append_event(
                            ctx.session,
                            ctx.room,
                            "recovery.node.created",
                            "dm",
                            "dm",
                            "system",
                            None,
                            {
                                "node_id": recovery_node["id"],
                                "source_node_id": node_id,
                                "target_node_id": recovery["to"],
                                "reason": replan_reason,
                                "scene_id": recovery_node.get("scene_id"),
                                "cost": recovery_node["recovery"]["cost"],
                                "turn_id": ctx.turn_id,
                            },
                            canon=True,
                        )
                        if cost_result["clock_min_delta"]:
                            self.repo.append_event(
                                ctx.session,
                                ctx.room,
                                "state.changed",
                                "table",
                                "table",
                                "system",
                                None,
                                {
                                    "field": "clock_min",
                                    "before": cost_result["clock_min_before"],
                                    "after": cost_result["clock_min_after"],
                                    "reason": "recovery_cost",
                                },
                                canon=True,
                            )
                    else:
                        # 关闭或达到上限：保持旧行为，避免硬卡关。
                        link = {
                            "to": recovery["to"],
                            "kind": recovery.get("kind"),
                            "condition": recovery.get("condition"),
                        }
                        replan = {
                            **recovery,
                            "mode": "relaxed_edge",
                            "reason": replan_reason,
                        }
                    state["replan_count"] = int(state.get("replan_count", 0) or 0) + 1
                    state["replan_log"] = (
                        list(state.get("replan_log") or [])
                        + [{"node_id": node_id, **replan}]
                    )[-5:]
        next_node = link.get("to") if link else None
        branch_active = active_branch(state)
        if branch_active and node_id in set(branch_active.get("node_ids") or []):
            record_branch_turn(state, node_id, action)
            branch_active = active_branch(state)
            branch_ids = set((branch_active or {}).get("node_ids") or [])
            if branch_active and (not next_node or str(next_node) not in branch_ids):
                branch_summary = build_branch_summary(branch_active)
                finished_branch = finish_branch(
                    state,
                    reason="returned",
                    summary=branch_summary,
                    next_node_id=str(next_node or ""),
                )
                if finished_branch:
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "story.branch.exited",
                        "table",
                        "table",
                        "system",
                        None,
                        {
                            "branch_id": finished_branch.get("branch_id"),
                            "anchor_node_id": finished_branch.get("anchor_node_id"),
                            "next_node_id": str(next_node or ""),
                            "turns": int(finished_branch.get("turns") or 0),
                            "summary": finished_branch.get("summary") or "",
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
        ending = None
        if next_node:
            state["current_node_id"] = next_node
            # 节点推进后旧的待发送提示失效。
            state.pop("pending_hint", None)
        else:
            if ctx.scene_id and ctx.scene_id != "main":
                # 单独场景可以独立调查，但终局必须回到队伍共享场景。
                self._save_scene_state(ctx, state)
                return {
                    "node_id": node_id,
                    "next": None,
                    "outcome": outcome,
                    "solo": True,
                    "blocked_finale": True,
                    "note": "单独行动已走到本线尽头；需要归队后与队伍一起进入终局。",
                }
            ending = select_ending(
                ctx.run_sheet,
                state,
                outcome,
                "" if auto_default else action,
                choice=choice,
            )
            if ending is None:
                # 故事无法落入任何既有结局时的兜底：运行时生成结局（kind=generated），
                # 优先采用 LLM 在 resolve_node 中提议的 dynamic_ending 文本，其次
                # run_sheet.generated_ending 模板，最后用通用默认收束。
                template = ctx.run_sheet.get("generated_ending")
                template = template if isinstance(template, dict) else {}
                proposal = args.get("dynamic_ending")
                proposal = proposal if isinstance(proposal, dict) else {}
                node_title = str(node.get("title") or node_id)
                ending_title_text = (
                    str(proposal.get("title") or "").strip()[:80]
                    or str(template.get("title") or "").strip()
                    or "未预设的收束"
                )
                ending_summary_text = (
                    str(proposal.get("summary") or "").strip()[:400]
                    or str(template.get("summary") or "").strip()
                    or f"故事在「{node_title}」处没有落入既有结局，选择在此收束。"
                )
                ending_epilogue_text = (
                    str(proposal.get("epilogue") or "").strip()[:400]
                    or str(template.get("epilogue") or "").strip()
                )
                ending = {
                    "id": "ending_generated",
                    "kind": "generated",
                    "source": (
                        "llm_proposed"
                        if proposal.get("title") or proposal.get("summary")
                        else "runtime_template"
                    ),
                    "title": ending_title_text,
                    "summary": ending_summary_text,
                    "epilogue": ending_epilogue_text,
                    "keywords": [],
                }
                if proposal.get("theme_axis"):
                    ending["theme_axis"] = str(proposal.get("theme_axis"))[:40]
                if proposal.get("value_tradeoff"):
                    ending["value_tradeoff"] = str(
                        proposal.get("value_tradeoff")
                    )[:200]
            if ending:
                if str(ending.get("kind") or "") == "generated":
                    record_generated_ending(state, ending)
                state["ending"] = ending.get("summary", "")
                state["ending_id"] = ending.get("id")
                state["ending_title"] = ending_title(ending)
                state["ending_kind"] = ending_kind(ending)
                state["ending_source"] = str(
                    ending.get("source") or "preset"
                )
                state["ending_epilogue"] = ending.get("epilogue", "")
                state["ending_check_result"] = outcome
                ending_keywords = [
                    str(item)
                    for item in (ending.get("keywords") or [])
                    if str(item)
                ]
                matched_action = any(
                    keyword in action for keyword in ending_keywords
                )
                # 结局是否成立与检定成败分开记录：显式选择/命中结局行动即使检定
                # 失败也属于“付出代价后成功达成结局”。
                achieved = bool(
                    explicit_choice
                    or auto_default
                    or matched_action
                    or not is_failure(outcome)
                )
                if explicit_choice:
                    ending_outcome_source = "explicit_choice"
                elif auto_default:
                    ending_outcome_source = "auto_default"
                elif choice_source == "inferred":
                    ending_outcome_source = "inferred_choice"
                elif matched_action:
                    ending_outcome_source = "matched_action"
                elif not is_failure(outcome):
                    ending_outcome_source = "check_result"
                else:
                    ending_outcome_source = "failure_check"
                state["ending_outcome"] = "success" if achieved else "failure"
                state["ending_outcome_source"] = ending_outcome_source
                # legacy: ending_choice 保留 __auto__ 字符串兼容旧消费者；
                # 新语义用 ending_choice_id + ending_choice_source 区分。
                state["ending_choice"] = (
                    "__auto__" if auto_default else str(choice or "")
                )
                state["ending_choice_id"] = (
                    choice if choice_source in {"explicit", "inferred"} else None
                )
                state["ending_choice_source"] = choice_source
                state["ending_choice_label"] = str(
                    ending.get("choice_label") or ending.get("title") or ""
                )
                state["ending_choice_narrative"] = str(
                    ending.get("choice_narrative") or ""
                )
                ctx.room.status = "ended"
                ctx.room.ended_at = utcnow()
                if ending.get("guaranteed"):
                    self.repo.append_event(
                        ctx.session,
                        ctx.room,
                        "ending.guaranteed_entered",
                        "system",
                        "dm",
                        "system",
                        None,
                        {
                            "ending_id": ending.get("id"),
                            "summary": ending.get("summary", ""),
                            "outcome": outcome,
                            "check_result": outcome,
                            "ending_outcome": state.get("ending_outcome", ""),
                            "choice_id": state.get("ending_choice_id"),
                            "choice_source": state.get("ending_choice_source"),
                            "node_id": node_id,
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
                ItemSettlementService(self.repo).settle(
                    ctx.session, ctx.room, ctx.ruleset
                )

        # 主线推进到暗线 deadline / 终局：未决定线程采用建议默认选择。
        # 进入 recovery 节点视为“已到达目的地节点所在位置”，避免因节点追加
        # 到列表末尾而把暗线 deadline 误判为提前越过。
        deadline_next = (
            replan.get("target_node_id")
            if replan.get("mode") == "recovery_node"
            else next_node
        )
        self.secret_threads.check_deadlines(
            ctx.session, ctx.room, node_id, deadline_next, ctx.run_sheet
        )
        self._sync_scene_position(ctx, state)
        self._save_scene_state(ctx, state)
        if replan:
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "replan.applied",
                "dm",
                "dm",
                "system",
                None,
                {
                    "node_id": node_id,
                    "next": next_node,
                    "reason": replan.get("reason"),
                    "mode": replan.get("mode"),
                    "recovery_node_id": replan.get("recovery_node_id"),
                    "target_node_id": replan.get("target_node_id"),
                    "condition_met": replan.get("condition_met"),
                    "link_kind": replan.get("link_kind") or replan.get("kind"),
                    "cost": replan.get("cost"),
                    "turn_id": ctx.turn_id,
                },
            )
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "node.resolved",
            "dm",
            "dm",
            "ai",
            None,
            {
                "node_id": node_id,
                "next": next_node,
                "outcome": outcome,
                "auto": bool(args.get("auto", False)),
                "link_kind": link.get("kind") if link else None,
                "ending_id": ending.get("id") if ending else None,
                "expired_traits": expired_traits,
                "turn_id": ctx.turn_id,
            },
            canon=True,
        )
        if ending:
            # 结局归档：独立事件，便于赛后复盘与统计各结局分布。
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "ending.reached",
                "table",
                "table",
                "system",
                None,
                {
                    "ending_id": ending.get("id"),
                    "title": ending_title(ending),
                    "kind": ending_kind(ending),
                    "source": state.get("ending_source", ""),
                    "summary": ending.get("summary", ""),
                    "epilogue": ending.get("epilogue", ""),
                    # legacy outcome保留；新语义分开记录：
                    # check_result=最后一轮检定；choice_id/source=结局路线；
                    # ending_outcome/source=结局达成结果及依据。
                    "outcome": outcome,
                    "check_result": outcome,
                    "ending_outcome": state.get("ending_outcome", ""),
                    "ending_outcome_source": state.get(
                        "ending_outcome_source", ""
                    ),
                    "choice": "__auto__" if auto_default else str(choice or ""),
                    "choice_id": state.get("ending_choice_id"),
                    "choice_source": choice_source,
                    "choice_label": str(
                        ending.get("choice_label") or ending.get("title") or ""
                    ),
                    "choice_narrative": str(ending.get("choice_narrative") or ""),
                },
                canon=True,
            )
        clue_ids = [
            clue["id"]
            for clue in ctx.run_sheet.get("clues", [])
            if clue.get("node_id") == node_id
        ]
        # recovery/dynamic 是运行期扩展节点，不进入“关键节点记忆”，避免污染剧情回顾。
        if not is_recovery_node(node) and not is_dynamic_node(node):
            self.repo.append_event(
                ctx.session,
                ctx.room,
                "memory.highlight",
                "system",
                "dm",
                "system",
                None,
                {
                    "kind": "key_node",
                    "node_id": node_id,
                    "title": node.get("title", node_id),
                    "clue_ids": clue_ids,
                    "text": f"关键节点解决：{node.get('title', node_id)}",
                },
            )
        if next_node:
            # 节点进入单独成行，便于按节点统计行动数、卡关和 Agent 表现。
            self.analytics.record_interaction(
                ctx.session,
                ctx.room,
                profile_id=None,
                input_type="node_enter",
                source_id=node_id,
                node_id=next_node,
                turn_id=ctx.turn_id,
            )
        return {
            "node_id": node_id,
            "next": next_node,
            "outcome": outcome,
            "auto": bool(args.get("auto", False)),
            "hook_events": hook_events,
            "ending": state.get("ending"),
            "ending_id": ending.get("id") if ending else None,
            "ending_title": ending_title(ending) if ending else "",
            "ending_kind": ending_kind(ending) if ending else "",
            "ending_outcome": state.get("ending_outcome") if ending else None,
            "ending_outcome_source": (
                state.get("ending_outcome_source") if ending else None
            ),
            "ending_check_result": outcome if ending else None,
            # canonical: choice 与 check_result / ending_outcome 拆分
            "choice_id": state.get("ending_choice_id") if ending else None,
            "choice_source": choice_source if ending else "none",
            # 叙事阶段需要知道玩家选了什么，避免检定失败被写成相反结局。
            "ending_choice": (
                ("__auto__" if auto_default else choice) if ending else None
            ),
            "choice": (
                "__auto__"
                if ending and auto_default
                else (choice if ending else None)
            ),
            "clues_gained": [
                str(item["clue"].get("id")) for item in discovered_clues
            ],
            "resolved": state.get("resolved_nodes", []),
            "replan": replan,
            "failure_consequence": failure_consequence,
            "expired_traits": expired_traits,
        }
