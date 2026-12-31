"""CoC 专属工具钩子与检定/理智/战斗后处理（从共享内核 ToolRegistry 剥离）。

归属：CoC 专属实现。通过 `app.rulesets.rule_plugins` 组合根绑定到 ToolRegistry，
共享内核不再包含 SAN/幸运/推骰/CoC 重伤链等方法与规则集名词。
"""

from __future__ import annotations

import copy
import secrets
from typing import Any

from app.application.check_service import CheckService
from app.application.effect_service import new_proposal_id
from app.rulesets.coc7e.madness_service import MadnessService
from app.config import settings
from app.domain.coc_madness import pick_bout, pick_long_term, schedule_bout
from app.domain.effects import EffectChange, EffectProposal
from app.domain.ruleset_profiles import supports_capability
from app.domain.rulesets.states import state_from_result
from app.rulesets.custom_d100.common import active_sheet
from app.rulesets.coc7e.keeper_policy import (
    apply_failure_forward,
    failure_forward_clock_minutes,
)
from app.domain.narration_pacing import scene_pressure_for


class CocToolHooksPlugin:
    plugin_id = "coc_hooks"
    handler_keys = ("coc_hidden_check", "coc_spend_luck", "coc_push_check", "lifecycle")
    handler_methods = (
        "_handle_coc_hidden_check",
        "_handle_coc_spend_luck",
        "_handle_coc_push_check",
        "_apply_sanity_consequences",
        "_after_effect_applied",
        "_handle_lifecycle",
    )

    def _after_check(
        self,
        ctx: Any,
        payload: dict[str, Any],
        *,
        sheet_before: dict[str, Any] | None = None,
        room_character: Any | None = None,
        sheet: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        before = sheet_before if isinstance(sheet_before, dict) else {}
        san_before = int(
            ((before.get("derived") or {}).get("san", before.get("sanity", 0)) or 0)
        )
        return self._apply_sanity_consequences(
            ctx,
            payload,
            san_before=san_before,
            room_character=room_character,
            sheet=sheet,
        )

    def _handle_coc_hidden_check(self, ctx: GameContext, args: dict) -> dict:
        """暗骰：结果只写 DM 频道，不进入玩家消息与骰子动画。"""
        return self._run_check(ctx, args, hidden=True)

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
        if not supports_capability(ctx.ruleset.descriptor, "spend_luck"):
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
        if not supports_capability(ctx.ruleset.descriptor, "push_check"):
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

    def _critical_failure_penalty(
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
            self._expire_madness(ctx, state)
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

    def _after_effect_applied(
        self,
        ctx: GameContext,
        applied: list[dict],
        *,
        room_character: Any | None = None,
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """CoC HP 变化后的重伤/濒死链：CON 保持意识、濒死与稳定。"""
        if not supports_capability(ctx.ruleset.descriptor, "coc_hp_conditions"):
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

    def _expire_madness(self, ctx: Any, state: dict[str, Any]) -> None:
        from app.rulesets.coc7e.madness_service import MadnessService

        MadnessService(self.repo).expire_for_room(ctx.session, ctx.room, state)

    def _failure_consequence_hook(
        self,
        ctx: Any,
        state: dict[str, Any],
        node_id: str,
        node: dict[str, Any],
        outcome: str,
        *,
        effects: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        effects = dict(effects or {})
        failure_consequence: dict[str, Any] | None = None
        if effects:
            failure_consequence = {
                "mode": "configured",
                "kind": "effects",
                "node_id": node_id,
                "outcome": outcome,
                "effects": effects,
            }
        elif settings.coc_failure_forward_enabled:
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
            penalty = self._critical_failure_penalty(ctx, state, node_id, node)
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
        return failure_consequence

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
