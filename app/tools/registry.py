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
from sqlalchemy.orm import Session

from app.application.check_service import CheckService
from app.application.effect_service import EffectService, new_proposal_id
from app.application.item_agent_service import ItemAgentService
from app.application.item_settlement_service import ItemSettlementService
from app.application.secret_thread_service import SecretThreadService
from app.application.trait_service import TraitRejected, TraitService
from app.config import settings
from app.domain.coc_intents import prepare_check_args, validate_coc_check
from app.domain.coc_skills import (
    SOCIAL_APPROACH_SKILLS,
    best_social_approach,
    is_skill_removed,
)
from app.domain.content import ContentPack
from app.domain.effects import EffectChange, EffectProposal, proposal_from_payload
from app.domain.item_visibility import (
    public_item_visible,
    record_node_participant,
)
from app.domain.rulesets.base import RuleSet
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import Effect
from app.domain.story_graph import (
    is_failure,
    record_resolution,
    resolve_outcome,
    select_ending,
    select_next_link,
)
from app.application.analytics_service import AnalyticsService
from app.application.keeper_policy import (
    apply_failure_forward,
    knowledge_for_trust,
    trust_label,
)
from app.application.replan_service import (
    apply_recovery_cost,
    choose_recovery_link,
    consume_recovery_availability,
    is_recovery_node,
    materialize_recovery_node,
    replan_eligible,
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
            "table",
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
        # 属性大小写等模型写法先归一；唯一意图可补齐缺失技能。
        args = prepare_check_args(args)
        sheet = active_sheet(ctx.room_character)
        skill_id = str(
            args.get("skill")
            or args.get("target_key")
            or args.get("attack")
            or args.get("spell")
            or args.get("ability")
            or ""
        )
        if str(args.get("kind") or "skill") != "characteristic" and skill_id:
            if is_skill_removed(sheet, skill_id):
                raise ValueError(f"技能已删除：{skill_id}")
        if ctx.ruleset.descriptor.id == "coc7e":
            rejection = validate_coc_check(sheet, args, ctx.action)
            if rejection:
                raise ValueError(rejection)
        outcome = CheckService(ctx.ruleset, ctx.pack, settings.dice_seed).resolve(
            sheet, args
        )
        payload = outcome.to_payload()
        intent_id = str(args.get("intent") or "").strip()
        if intent_id:
            # 供节点相关性判断使用：属性检定也能通过 intent 对应到技能族。
            payload["intent"] = intent_id
        # 记录本回合四态，resolve_node 用它决定分支与结局。
        state_value = payload.get("state")
        if state_value:
            ctx.check_states.append(str(state_value))

        # 检定自带的效果（如理智损失）在这里落地，并统一写 effect.applied + state.changed。
        if outcome.effect_result and outcome.effect_result.applied:
            self.repo.update_character(
                ctx.session, ctx.room_character, outcome.effect_result.actor
            )
            self.effects.record_applied(
                ctx.session,
                ctx.room,
                outcome.effect_result.applied,
                source_type="check",
                source_id=str(payload.get("kind") or "check"),
                reason="check_effect",
            )

        self.repo.append_event(
            ctx.session,
            ctx.room,
            "check.resolved",
            "table",
            "table",
            "system",
            None,
            payload,
        )
        return payload

    def _handle_npc_talk(self, ctx: GameContext, args: dict) -> dict:
        """NPC 交涉：社交检定 + 信任分层，只返回当前信任层允许的信息。

        这是 CoC 守秘人契约的确定性部分：
        - 社交结果决定 trust；trust 决定能拿到哪一层 knowledge；
        - 永远不返回 ``secret``，避免模型改写或暗示泄密；
        - trust 存在房间状态 ``npc_trust``，跨回合/跨玩家共享。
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
        check_payload = self._handle_check(
            ctx,
            {
                "kind": "skill",
                "skill": skill,
                "difficulty": str(args.get("difficulty") or "regular"),
            },
        )
        outcome = str(check_payload.get("state") or "auto")

        state = dict(ctx.room.state_json or {})
        # 必须新建 dict：直接改 room.state_json 里的嵌套对象会让
        # SQLAlchemy 认为 JSON 列没有变化，从而不落库。
        trust_map = dict(state.get("npc_trust") or {})
        before = int(trust_map.get(npc_id) or 0)
        if outcome == "critical_success":
            after = min(3, before + 2)
        elif outcome == "success":
            after = min(3, before + 1)
        elif outcome == "critical_failure":
            after = max(0, before - 1)
        else:
            after = before
        trust_map[npc_id] = after
        state["npc_trust"] = trust_map
        self.repo.update_state(ctx.session, ctx.room, state)

        before_items = knowledge_for_trust(npc, before)
        after_items = knowledge_for_trust(npc, after)
        new_items = [item for item in after_items if item not in before_items]
        payload = {
            "npc_id": npc_id,
            "npc_name": npc.get("name") or npc_id,
            "role": npc.get("role", ""),
            "goal": npc.get("goal", ""),
            "attitude": npc.get("attitude", ""),
            "approach": approach,
            "requested_approach": requested_approach,
            "auto_selected": auto_selected,
            "skill": skill,
            "check": check_payload,
            "trust_before": before,
            "trust_after": after,
            "trust_label": trust_label(after),
            "refused": is_failure(outcome),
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
                "new_knowledge": new_items,
                "turn_id": ctx.turn_id,
            },
            canon=True,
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
        return result

    def _handle_propose_effect(self, ctx: GameContext, args: dict) -> dict:
        """多字段效果提议：LLM 只提议，由规则引擎裁决。"""
        proposal = proposal_from_payload(
            args,
            proposal_id=new_proposal_id(),
            turn_id=ctx.turn_id,
        )
        return self.effects.propose_and_apply(
            ctx.session, ctx.room, ctx.room_character, proposal, ctx.ruleset
        )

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
        if container == "personal":
            owner_profile_id = int(
                args.get("recipient_profile_id") or ctx.member.profile_id or 0
            )
            if not owner_profile_id:
                raise ValueError("个人道具缺少获得者")
            self._ensure_personal_capacity(ctx, owner_profile_id)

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
            container=container,
            item_type=item_type,
            name=str(output.get("name") or "未命名道具")[:80],
            description=str(output.get("description") or "")[:300],
            uses_remaining=uses_remaining,
            effects=list(output.get("effects") or []),
            visibility=str(
                output.get("visibility")
                or ("public" if item_type == "key_item" else "personal")
            ),
            node_id=str(output.get("node_id") or args.get("node_id") or "") or None,
            clue_id=str(output.get("clue_id") or args.get("clue_id") or "") or None,
            source_type=str(args.get("source_type") or "story_event"),
            source_id=str(args.get("source_id") or ""),
        )
        item_dict = self.repo.item_to_dict(item)
        visibility = "table" if container == "public" else f"player:{owner_profile_id}"
        channel = "table"
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.created",
            channel,
            visibility,
            "ai",
            None,
            {"item": item_dict},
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
            },
        )
        a2a = {
            **identity,
            "status": "ok",
            "latency_ms": latency_ms,
            "usage": response.get("usage") or {},
            "output": output,
        }
        return {"item": item_dict, "a2a": a2a}

    def _ensure_personal_capacity(
        self, ctx: GameContext, owner_profile_id: int
    ) -> None:
        items = self.repo.list_items(
            ctx.session,
            ctx.room.id,
            profile_id=owner_profile_id,
            include_public=False,
            container="personal",
            status="active",
        )
        if len(items) >= settings.item_personal_capacity:
            raise ValueError(f"个人背包已满（上限 {settings.item_personal_capacity}）")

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
        if container == "personal":
            owner_profile_id = int(
                args.get("recipient_profile_id") or ctx.member.profile_id or 0
            )
            if not owner_profile_id:
                raise ValueError("个人道具缺少获得者")
            self._ensure_personal_capacity(ctx, owner_profile_id)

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
            container=container,
            item_type=item_type,
            name=name[:80],
            description=str(args.get("description") or "")[:300],
            uses_remaining=uses_remaining,
            effects=effects,
            visibility="public" if item_type == "key_item" else "personal",
            node_id=node_id,
            clue_id=clue_id,
            source_type=str(args.get("source_type") or "grant"),
            source_id=str(args.get("source_id") or ""),
        )
        item_dict = self.repo.item_to_dict(item)
        visibility = "table" if container == "public" else f"player:{owner_profile_id}"
        self.repo.append_event(
            ctx.session,
            ctx.room,
            "item.created",
            "table",
            visibility,
            "system" if args.get("source_type") == "engine" else "ai",
            None,
            {"item": item_dict, "source": "grant"},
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
            if profile_id is None or item.owner_profile_id != profile_id:
                raise ValueError("这不是你的道具")
        elif item.container != "public":
            raise ValueError(f"未知道具容器：{item.container}")
        else:
            state = dict(ctx.room.state_json or {})
            if not public_item_visible(state, item.node_id, profile_id):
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
            "table" if item.container == "public" else f"player:{item.owner_profile_id}"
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
        state = dict(ctx.room.state_json or {})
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
        self.repo.update_state(ctx.session, ctx.room, state)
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

    def _handle_move_token(self, ctx: GameContext, args: dict) -> dict:
        token_id = str(args.get("token_id", "player"))
        to = str(args.get("to", ""))
        scene_json = copy.deepcopy(ctx.scene.scene_json)
        token = next(
            (item for item in scene_json.get("tokens", []) if item["id"] == token_id),
            None,
        )
        if token is None:
            raise ValueError(f"token 不存在：{token_id}")
        if not to:
            raise ValueError("缺少目标位置")
        before = token.get("position")
        token["position"] = to
        token["visible"] = True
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
            {"token_id": token_id, "from": before, "to": to},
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
        return {"token_id": token_id, "from": before, "to": to}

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
        """GM 密语：只发给当前玩家，确定性隔离在事件可见性层。"""
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("密语不能为空")
        profile_id = ctx.member.profile_id
        if profile_id is None:
            raise ValueError("AI 成员没有玩家 GM 频道")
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
        state = dict(ctx.room.state_json or {})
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
        self.repo.update_state(ctx.session, ctx.room, state)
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

    def _handle_resolve_node(self, ctx: GameContext, args: dict) -> dict:
        node_id = str(args.get("node_id", ""))
        state = dict(ctx.room.state_json)
        current_node_id = state.get("current_node_id")
        if current_node_id and node_id != current_node_id:
            raise ValueError(f"只能结算当前节点：{current_node_id}")
        nodes = ctx.run_sheet.get("key_nodes", [])
        node = next((item for item in nodes if item["id"] == node_id), None)
        if node is None:
            raise ValueError(f"节点不存在：{node_id}")

        # 真实检定结果优先；LLM 规划阶段传入的 pending 只作为兜底。
        outcome = resolve_outcome(
            requested=args.get("outcome"), check_states=ctx.check_states
        )
        # 玩家可能通过工具参数显式指定选择；和行动原文一起参与关键词匹配。
        action = ctx.action
        choice = args.get("choice")
        if choice:
            action = f"{action} {choice}".strip()

        record_resolution(state, node, outcome)
        # recovery 节点结算后关闭 source 的临时绕行边，避免同一处反复无条件绕行。
        if is_recovery_node(node):
            consume_recovery_availability(state, node)
        for clue in ctx.run_sheet.get("clues", []):
            if clue.get("node_id") == node_id and clue["id"] not in state.get(
                "clues", []
            ):
                state.setdefault("clues", []).append(clue["id"])

        # 记录参与该节点的角色，供公共关键道具做“相关角色”可见性。
        record_node_participant(state, node_id, ctx.member.profile_id)
        # 关键节点伴生道具：由引擎触发、仍调用道具 Agent 写入公共背包。
        self._grant_node_key_items(ctx, node, node_id)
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
                # CoC 预设节点大多没有 failure_effects：
                # 用确定性的时间/压力代价保证“失败也前进，但不白给”。
                failure_consequence = apply_failure_forward(
                    state,
                    ruleset_id=ctx.ruleset.descriptor.id,
                    node_id=node_id,
                    outcome=outcome,
                    clock_min=settings.coc_failure_clock_min,
                )
                if failure_consequence:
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
                        self.repo.update_run_sheet(
                            ctx.session, ctx.room, recovery_sheet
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
        ending = None
        if next_node:
            state["current_node_id"] = next_node
            # 节点推进后旧的待发送提示失效。
            state.pop("pending_hint", None)
        else:
            ending = select_ending(ctx.run_sheet, state, outcome, action)
            if ending:
                state["ending"] = ending.get("summary", "")
                state["ending_id"] = ending.get("id")
                state["ending_epilogue"] = ending.get("epilogue", "")
                state["ending_outcome"] = outcome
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
        self.repo.update_state(ctx.session, ctx.room, state)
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
                    "summary": ending.get("summary", ""),
                    "epilogue": ending.get("epilogue", ""),
                    "outcome": outcome,
                },
                canon=True,
            )
        clue_ids = [
            clue["id"]
            for clue in ctx.run_sheet.get("clues", [])
            if clue.get("node_id") == node_id
        ]
        # recovery 是系统过渡节点，不进入“关键节点记忆”，避免污染剧情回顾。
        if not is_recovery_node(node):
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
            "ending": state.get("ending"),
            "ending_id": ending.get("id") if ending else None,
            "resolved": state.get("resolved_nodes", []),
            "replan": replan,
            "failure_consequence": failure_consequence,
            "expired_traits": expired_traits,
        }
