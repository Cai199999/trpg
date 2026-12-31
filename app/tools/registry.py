"""规则集作用域的工具网关。

- 工具白名单与参数 schema 由当前规则引擎提供；
- 通用工具（掷骰、地图、节点）在这里实现；
- 规则相关工具通过 handler_key 调用引擎的 resolve_check / apply_effects；
- 所有状态变更写事件，事件带房间锁定的规则版本。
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
from app.domain.content import ContentPack
from app.domain.effects import EffectChange, EffectProposal, proposal_from_payload
from app.domain.item_visibility import (
    item_capacity,
    public_item_visible,
    record_clue_participant,
    record_node_participant,
)
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import Effect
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
from app.rulesets.rule_plugins import bind_rule_tool_plugins
from app.tools.plugins.branching import BranchingToolPlugin
from app.tools.plugins.items import ItemClueToolPlugin
from app.tools.plugins.world import WorldToolPlugin
from app.tools.policy import HOST_AGENT, ToolPolicyGuard
from app.domain.ruleset_profiles import supports_capability
from app.domain.rulesets.spi import (
    annotate_hidden_check,
    is_auxiliary_check,
    normalize_check_request,
    resolve_check_request,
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
from app.domain.rulesets.spi import active_sheet_for as active_sheet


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
    # P1-2 统一 Policy Guard 身份/阶段/确认与幂等缓存（引擎内部上下文默认受信）。
    agent_id: str = HOST_AGENT
    phase: str = "tool_loop"
    confirmation_confirmed: bool = False
    idempotency_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    trace_id: str = ""


class ToolRegistry(
    ItemClueToolPlugin,
    BranchingToolPlugin,
    WorldToolPlugin,
):
    """所有地图、角色、节点变更的唯一入口；agent 只能调用这里的工具。

    核心基础工具与网关留在本模块；战斗/物品线索/分支链路处理器由
    `app/tools/plugins` 的 Mixin 插件挂载，执行前统一经 Policy Guard。
    """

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
        self.policy_guard = ToolPolicyGuard()
        bind_rule_tool_plugins(self)

    @staticmethod
    def tool_plugins() -> list[dict[str, object]]:
        """返回已挂载的工具插件摘要（调试/质量中台可见）。"""
        from app.tools.plugins import tool_plugin_summary

        return tool_plugin_summary()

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

    @staticmethod
    def _idempotency_key(tool: str, args: dict[str, Any]) -> str:
        explicit = args.get("idempotency_key") or args.get("_idempotency_key")
        if explicit:
            return f"{tool}:k:{str(explicit)[:120]}"
        canonical = json.dumps(
            args,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
        return f"{tool}:a:{digest}"

    def execute(
        self, ctx: GameContext, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        spec_list = list(ctx.ruleset.tool_specs(pack=ctx.pack))
        specs = {spec.name: spec for spec in spec_list}
        spec = specs.get(tool)
        if spec is None:
            return {"ok": False, "error": f"当前规则不允许工具：{tool}"}
        # 统一 Policy Guard：元数据白名单、可见性/Agent、阶段与确认检查。
        decision = self.policy_guard.evaluate(ctx, spec, args)
        if not decision.allowed:
            return {
                "ok": False,
                "error": decision.message,
                "code": decision.code,
                "policy": decision.to_dict(),
            }
        try:
            validate(instance=args, schema=spec.parameters)
        except ValidationError as exc:
            return {
                "ok": False,
                "error": f"工具参数非法：{exc.message}",
                "code": "TOOL_ARGS_INVALID",
                "policy": decision.to_dict(),
            }

        metadata = decision.metadata
        cache_key = ""
        if metadata is not None and metadata.idempotent:
            cache_key = self._idempotency_key(tool, args)
            cached = ctx.idempotency_cache.get(cache_key)
            if isinstance(cached, dict):
                replayed = copy.deepcopy(cached)
                replayed["idempotent_replay"] = True
                return replayed

        handler = getattr(self, f"_handle_{spec.handler_key}", None)
        if handler is None:
            return {
                "ok": False,
                "error": f"未实现工具处理器：{spec.handler_key}",
                "code": "TOOL_HANDLER_MISSING",
                "policy": decision.to_dict(),
            }
        try:
            result = {
                "ok": True,
                "result": handler(ctx, args),
                "policy": decision.to_dict(),
            }
        except Exception as exc:  # 工具失败返回结构化错误，不改状态
            return {
                "ok": False,
                "error": str(exc),
                "code": "TOOL_EXECUTION_FAILED",
                "policy": decision.to_dict(),
            }
        if cache_key:
            ctx.idempotency_cache[cache_key] = copy.deepcopy(result)
        return result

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
        # 通用内核只做 SPI 调用：参数归一与语义解析由规则集可选钩子实现。
        args = normalize_check_request(ctx.ruleset, args)
        room_character, sheet, actor_name = self._resolve_check_actor(
            ctx, args.get("actor")
        )
        args, resolution = resolve_check_request(
            ctx.ruleset, sheet, args, ctx.action
        )
        after_check = getattr(self, "_after_check", None)
        sheet_before = copy.deepcopy(sheet) if callable(after_check) else None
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
        # 规则集可声明“伴随检定”不参与本轮主线成败判定；暗骰同样不参与。
        auxiliary = is_auxiliary_check(ctx.ruleset, payload)
        payload["auxiliary_check"] = bool(auxiliary)
        if state_value and not hidden and not auxiliary:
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
            payload = annotate_hidden_check(ctx.ruleset, payload)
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
            # 检定效果已写回角色卡；规则集后处理必须基于最新 sheet。
            sheet = active_sheet(room_character)

        if callable(after_check):
            payload = after_check(
                ctx,
                payload,
                sheet_before=sheet_before,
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
        hook = getattr(self, "_after_effect_applied", None)
        conditions = (
            hook(ctx, result.get("applied") or [], state=state)
            if callable(hook)
            else {}
        )
        if isinstance(state.get("combat"), dict) and state["combat"].get("active"):
            self._save_scene_state(ctx, state)
        if conditions:
            result["combat_conditions"] = conditions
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
            hook = getattr(self, "_after_effect_applied", None)
            conditions = (
                hook(ctx, result.get("applied") or [], state=state)
                if callable(hook)
                else {}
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
        可以携带属性效果（例如恢复角色资源），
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





    # ---- 简化回合制战斗与重伤/濒死链（CoC 适配） ----













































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
        hook = getattr(self, "_expire_madness", None)
        if callable(hook):
            hook(ctx, state)
        return minutes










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
        temp_snapshot_override: dict[str, Any] | None = None
        if not bool(args.get("branch_only")) and active_branch(state) is None:
            raw_dynamic = args.get("dynamic_node")
            pending_dynamic_pre = state.get("pending_dynamic_node")
            has_pending = bool(
                isinstance(pending_dynamic_pre, dict)
                and str(pending_dynamic_pre.get("source_node_id") or "")
                == node_id
            )
            if (isinstance(raw_dynamic, dict) and raw_dynamic) or has_pending:
                # 临时分支入口在节点结算副作用/钩子触发前先拍正史快照，
                # 返回主线时恢复（不保留分支期间或入口产生的临时变更）。
                temp_snapshot_override = snapshot_temp_branch_state(state)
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
                branch_mode=str(args.get("branch_mode") or BRANCH_MODE_RETURN),
                force_new_branch=bool(args.get("force_new_branch")),
                existing_chain_id=str(args.get("existing_chain_id") or ""),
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
                "chain_id": branch_result.get("chain_id") or "",
                "parent_chain_id": branch_result.get("parent_chain_id") or "",
                "branch_mode": branch_result.get("mode") or BRANCH_MODE_RETURN,
                "archived_count": int(branch_result.get("archived_count") or 0),
            }

        # 真实检定结果优先；LLM 规划阶段传入的 pending 只作为兜底。
        outcome = resolve_outcome(
            requested=args.get("outcome"), check_states=ctx.check_states
        )
        # 终局节点：玩家显式选择（界面/API/规划器）优先；文本推断只在无歧义时生效。
        action = ctx.action
        _early_branch = active_branch(state)
        _early_new_mainline_node = bool(
            _early_branch
            and normalize_branch_mode(_early_branch.get("mode")) in NEW_MAINLINE_MODES
            and node_id in set(_early_branch.get("node_ids") or [])
        )
        terminal_choices = (
            available_ending_choices(ctx.run_sheet, state)
            if not node.get("links") and not _early_new_mainline_node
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
                penalty_hook = getattr(self, "_critical_failure_penalty", None)
                penalty = (
                    penalty_hook(ctx, state, node_id, node)
                    if callable(penalty_hook)
                    else {}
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
                penalty_hook = getattr(self, "_critical_failure_penalty", None)
                penalty = (
                    penalty_hook(ctx, state, node_id, node)
                    if callable(penalty_hook)
                    else {}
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
            hook = getattr(self, "_failure_consequence_hook", None)
            if callable(hook):
                failure_consequence = hook(
                    ctx,
                    state,
                    node_id,
                    node,
                    outcome,
                    effects=effects,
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
        active_direction = active_branch(state)
        active_direction_mode = (
            normalize_branch_mode(active_direction.get("mode"))
            if active_direction
            else BRANCH_MODE_RETURN
        )
        on_new_mainline_node = bool(
            active_direction
            and active_direction_mode in NEW_MAINLINE_MODES
            and node_id in set(active_direction.get("node_ids") or [])
        )
        if (
            isinstance(dynamic_proposal, dict)
            and dynamic_proposal
            and not on_new_mainline_node
        ):
            branch_result = self._materialize_dynamic_branch(
                ctx,
                state,
                node,
                node_id,
                action,
                dynamic_proposal,
                original_link,
                temp_state_snapshot_override=temp_snapshot_override,
            )
            if branch_result and branch_result.get("next"):
                branch_nodes = list(branch_result.get("nodes") or [])
                dynamic_node = branch_nodes[0] if branch_nodes else None
                link = {"to": branch_result["next"], "kind": "dynamic"}
        # P4 新走向：当前节点没有预生成下一节点时，由动态分支 Agent 按需续写，
        # 或按玩家收束入口生成新的 generated 结局；不强制返回原主线。
        if link is None and on_new_mainline_node:
            fork_end_requested = str(args.get("fork_action") or "") == "end"
            fork_step = self._continue_fork_direction(
                ctx,
                state,
                node,
                node_id,
                action,
                active_direction or {},
                force_ending=fork_end_requested,
            )
            if fork_step.get("next"):
                link = {"to": fork_step["next"], "kind": "dynamic"}
            elif isinstance(fork_step.get("ending"), dict):
                args = {
                    **args,
                    "dynamic_ending": dict(fork_step["ending"]),
                }
            else:
                raise ValueError("新走向未能生成下一段或收束结局，请稍后重试")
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
            branch_mode_now = normalize_branch_mode((branch_active or {}).get("mode"))
            if (
                branch_active
                and branch_mode_now == BRANCH_MODE_RETURN
                and (not next_node or str(next_node) not in branch_ids)
            ):
                branch_summary = build_branch_summary(branch_active)
                finished_branch = finish_branch(
                    state,
                    reason="returned",
                    summary=branch_summary,
                    next_node_id=str(next_node or ""),
                )
                if finished_branch:
                    restore_temp_branch_state(
                        state,
                        finished_branch.get("temp_state_snapshot")
                        if isinstance(
                            finished_branch.get("temp_state_snapshot"), dict
                        )
                        else {},
                        branch_id=str(finished_branch.get("branch_id") or ""),
                    )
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
                            "mode": branch_mode_now,
                            "role": str(finished_branch.get("role") or ""),
                            "anchor_node_id": finished_branch.get("anchor_node_id"),
                            "next_node_id": str(next_node or ""),
                            "turns": int(finished_branch.get("turns") or 0),
                            "chain_id": str(finished_branch.get("chain_id") or ""),
                            "summary": finished_branch.get("summary") or "",
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
                    temp_chain_id = str(finished_branch.get("chain_id") or "")
                    if temp_chain_id:
                        finish_chain(
                            state,
                            temp_chain_id,
                            status="ended",
                            summary=str(finished_branch.get("summary") or ""),
                        )
                        self.repo.append_event(
                            ctx.session,
                            ctx.room,
                            "story.chain.completed",
                            "table",
                            "table",
                            "system",
                            None,
                            {
                                "chain_id": temp_chain_id,
                                "mode": CHAIN_MODE_TEMP,
                                "status": "ended",
                                "summary": finished_branch.get("summary") or "",
                            },
                            canon=True,
                        )
            elif (
                branch_active
                and branch_mode_now in NEW_MAINLINE_MODES
                and next_node
                and str(next_node) not in branch_ids
            ):
                # 新走向节点跳出了走向外（例如被主线回退边接走）：按退出记录，
                # 新走向未收束为结局。
                finished_branch = finish_branch(
                    state,
                    reason="forked",
                    summary=build_branch_summary(branch_active),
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
                            "mode": branch_mode_now,
                            "role": str(finished_branch.get("role") or ""),
                            "anchor_node_id": finished_branch.get("anchor_node_id"),
                            "next_node_id": str(next_node or ""),
                            "turns": int(finished_branch.get("turns") or 0),
                            "archived_count": len(
                                finished_branch.get("archived_path") or []
                            ),
                            "chain_id": str(finished_branch.get("chain_id") or ""),
                            "summary": finished_branch.get("summary") or "",
                            "turn_id": ctx.turn_id,
                        },
                        canon=True,
                    )
                    forked_chain_id = str(finished_branch.get("chain_id") or "")
                    if forked_chain_id:
                        finish_chain(
                            state,
                            forked_chain_id,
                            status="archived",
                            summary=str(finished_branch.get("summary") or ""),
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
            if on_new_mainline_node:
                # 新走向收束：使用动态分支 Agent 生成的结局内容，而不是既有预设结局。
                ending = None
            else:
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
                branch_for_ending = active_branch(state) if on_new_mainline_node else None
                ending = {
                    "id": (
                        f"ending_branch__{str((branch_for_ending or {}).get('branch_id') or 'branch')}"
                        if on_new_mainline_node
                        else "ending_generated"
                    ),
                    "kind": "generated",
                    "source": (
                        "branch_agent"
                        if on_new_mainline_node
                        else (
                            "llm_proposed"
                            if proposal.get("title") or proposal.get("summary")
                            else "runtime_template"
                        )
                    ),
                    "title": ending_title_text,
                    "summary": ending_summary_text,
                    "epilogue": ending_epilogue_text,
                    "keywords": [],
                }
                if on_new_mainline_node and branch_for_ending:
                    ending["origin"] = "branch"
                    ending["branch_id"] = str(
                        branch_for_ending.get("branch_id") or ""
                    )
                if proposal.get("theme_axis"):
                    ending["theme_axis"] = str(proposal.get("theme_axis"))[:40]
                if proposal.get("value_tradeoff"):
                    ending["value_tradeoff"] = str(
                        proposal.get("value_tradeoff")
                    )[:200]
            if ending and on_new_mainline_node:
                self._prevalidate_new_mainline_ending(ctx, state, ending)
            if ending:
                if on_new_mainline_node:
                    active_now = active_branch(state)
                    if active_now is not None:
                        set_branch_ending(state, str(ending.get("id") or ""))
                        finished_branch = finish_branch(
                            state,
                            reason="ended",
                            summary=str(ending.get("summary") or "")
                            or build_branch_summary(active_now),
                            next_node_id="",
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
                                    "mode": normalize_branch_mode(
                                        finished_branch.get("mode")
                                    ),
                                    "role": str(finished_branch.get("role") or ""),
                                    "anchor_node_id": finished_branch.get(
                                        "anchor_node_id"
                                    ),
                                    "next_node_id": "",
                                    "ending_id": str(ending.get("id") or ""),
                                    "turns": int(
                                        finished_branch.get("turns") or 0
                                    ),
                                    "archived_count": len(
                                        finished_branch.get("archived_path") or []
                                    ),
                                    "chain_id": str(
                                        finished_branch.get("chain_id") or ""
                                    ),
                                    "summary": finished_branch.get("summary")
                                    or "",
                                    "turn_id": ctx.turn_id,
                                },
                                canon=True,
                            )
                            chain_id = str(
                                finished_branch.get("chain_id") or ""
                            )
                            if chain_id:
                                from app.domain.session_overlay import (
                                    effective_run_sheet,
                                )

                                if str(ending.get("kind") or "") == "generated":
                                    record_generated_ending(state, ending)
                                effective_after = effective_run_sheet(
                                    ctx.room.run_sheet_json or {}, state
                                )
                                chain_node_ids = set(
                                    str(item)
                                    for item in (
                                        finished_branch.get("node_ids") or []
                                    )
                                )
                                chain_nodes = [
                                    item
                                    for item in (
                                        effective_after.get("key_nodes") or []
                                    )
                                    if isinstance(item, dict)
                                    and str(item.get("id") or "")
                                    in chain_node_ids
                                ]
                                pre_state = (
                                    finished_branch.get("pre_fork_state")
                                    if isinstance(
                                        finished_branch.get("pre_fork_state"),
                                        dict,
                                    )
                                    else {}
                                )
                                pre_values = (
                                    pre_state.get("values")
                                    if isinstance(pre_state.get("values"), dict)
                                    else {}
                                )
                                repo_events = self.repo.list_events(
                                    ctx.session, ctx.room.id
                                )
                                quality_report = build_chain_quality_report(
                                    mode=normalize_branch_mode(
                                        finished_branch.get("mode")
                                    ),
                                    play_mode=room_play_mode(ctx.room),
                                    base_sheet=ctx.room.run_sheet_json or {},
                                    after_sheet=effective_after,
                                    before_state={
                                        "clues": pre_values.get("clues") or [],
                                        "resolved_nodes": pre_values.get(
                                            "resolved_nodes"
                                        )
                                        or [],
                                        "ending_id": pre_values.get("ending_id")
                                        or "",
                                        "current_node_id": pre_values.get(
                                            "current_node_id"
                                        )
                                        or "",
                                    },
                                    after_state={
                                        "clues": list(state.get("clues") or []),
                                        "resolved_nodes": list(
                                            state.get("resolved_nodes") or []
                                        ),
                                        "ending_id": str(ending.get("id") or ""),
                                        "current_node_id": str(
                                            state.get("current_node_id") or ""
                                        ),
                                    },
                                    branch_record=finished_branch,
                                    nodes=chain_nodes,
                                    events=repo_events,
                                    branch_facts=finished_branch.get(
                                        "branch_facts"
                                    )
                                    or [],
                                    hidden_character_terms=self._hidden_character_terms(
                                        ctx, state
                                    ),
                                    experiment=(
                                        state.get("quality_experiment")
                                        if isinstance(
                                            state.get("quality_experiment"), dict
                                        )
                                        else None
                                    ),
                                )
                                finish_chain(
                                    state,
                                    chain_id,
                                    status="ended",
                                    summary=str(ending.get("summary") or ""),
                                    ending_id=str(ending.get("id") or ""),
                                    quality_report=quality_report,
                                )
                                try:
                                    from app.application.story_chain_eval_platform import (
                                        record_evaluation,
                                    )

                                    chain_for_eval = get_chain(state, chain_id) or {}
                                    record_evaluation(
                                        ctx.session,
                                        room_id=getattr(ctx.room, "id", None),
                                        chain_id=chain_id,
                                        report=quality_report,
                                        parent_chain_id=str(
                                            chain_for_eval.get("parent_chain_id")
                                            or ""
                                        ),
                                        depth=int(
                                            chain_for_eval.get("depth") or 0
                                        ),
                                        mode=normalize_branch_mode(
                                            finished_branch.get("mode")
                                        ),
                                        play_mode=room_play_mode(ctx.room),
                                        role_visibility_policy=str(
                                            chain_for_eval.get(
                                                "role_visibility_policy"
                                            )
                                            or ""
                                        ),
                                        source="runtime",
                                    )
                                except Exception:  # noqa: BLE001 - 中台入库失败不阻断结算
                                    pass
                                self.repo.append_event(
                                    ctx.session,
                                    ctx.room,
                                    "story.chain.completed",
                                    "table",
                                    "table",
                                    "system",
                                    None,
                                    {
                                        "chain_id": chain_id,
                                        "mode": normalize_branch_mode(
                                            finished_branch.get("mode")
                                        ),
                                        "status": "ended",
                                        "ending_id": str(
                                            ending.get("id") or ""
                                        ),
                                        "quality_passed": bool(
                                            quality_report.get("passed")
                                        ),
                                        "failed_codes": list(
                                            quality_report.get(
                                                "hard_gate_failed", []
                                            )
                                        ),
                                        "turn_id": ctx.turn_id,
                                    },
                                    canon=True,
                                )
                                if not quality_report.get("passed"):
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
                                            "stage": "completion",
                                            "failed_codes": list(
                                                quality_report.get(
                                                    "hard_gate_failed", []
                                                )
                                            ),
                                            "turn_id": ctx.turn_id,
                                        },
                                        canon=False,
                                    )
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
