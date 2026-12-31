"""NPC 对话/修复与钩子事件工具插件（从 registry 拆出）。

P2-3 从 `app/tools/registry.py` 抽离：NPC 社交检定、信任行为、修复与钩子事件结算，
通过 Mixin 挂载到 ToolRegistry，handler 仍由统一 Policy Guard 与 schema 校验保护。
"""

from __future__ import annotations

from typing import Any

from app.rulesets.coc7e.keeper_policy import (
    all_behavior_flag_names,
    behavior_flag_names,
    behavior_for_trust,
    knowledge_for_trust,
    trust_label,
)
from app.config import settings
from app.domain.coc_skills import SOCIAL_APPROACH_SKILLS, best_social_approach
from app.domain.item_visibility import record_clue_participant
from app.domain.play_mode import character_visibility_policy, room_play_mode
from app.domain.rulesets.dice import DiceRng
from app.domain.story_graph import condition_matches, is_failure
from app.rulesets.custom_d100.common import active_sheet


class CocNpcToolPlugin:
    """CoC NPC 交涉/修复与钩子事件工具插件（CoC 专属规则实现）。"""

    plugin_id = "coc_npc"
    handler_keys = ("npc_talk", "npc_repair")
    handler_methods = (
        "_handle_npc_talk",
        "_apply_npc_behavior",
        "_handle_npc_repair",
        "_trigger_hook_events",
        "_apply_hook_consequences",
    )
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

    def _trigger_hook_events(
        self, ctx: GameContext, node_id: str, state: dict
    ) -> list[dict]:
        """节点结算时让角色背景钩子进入剧情（数据驱动，不写死具体故事）。"""
        injection = str(getattr(ctx.room_character, "story_injection", "") or "story_agent")
        if character_visibility_policy(room_play_mode(ctx.room), injection) != "visible":
            # 调查模式或策略隐藏时，角色钩子原文不可进入工具/事件/提示，也
            # 不应按隐藏字段触发 character.hook 事件。
            return []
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

