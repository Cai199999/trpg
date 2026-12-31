"""对局主持 Agent 的节点判定与自动兜底服务（Stage 3 拆分）。

负责：判断检定是否对应当前关键节点、校验 resolve_node 合法性、LLM 漏调时
的确定性自动节点推进与偏离检测。结局收束仍复用 domain/story_graph。
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.orm import Session

from app.application.replan_service import is_dynamic_node, is_recovery_node
from app.domain.errors import GameError
from app.domain.session_overlay import effective_run_sheet
from app.domain.story_graph import available_ending_choices, infer_ending_choice
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class NodeResolutionService:
    def __init__(
        self,
        repo: GameRepository,
        tools: Any,
        *,
        resolve_room_ruleset: Callable[[Session, Room], tuple[Any, Any]],
    ) -> None:
        self.repo = repo
        self.tools = tools
        self.resolve_room_ruleset = resolve_room_ruleset

    def can_resolve_node(
        self,
        ctx: Any,
        node_id: str,
        tool_results: list[dict],
        action: str,
    ) -> bool:
        """校验 LLM 的 resolve_node 是否真的在处理当前节点。"""
        state = dict(ctx.room.state_json or {})
        if not node_id or node_id != state.get("current_node_id"):
            return False
        node = next(
            (
                item
                for item in (ctx.run_sheet or {}).get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None:
            return False
        if self.node_check_relevant(
            node, tool_results, ruleset=getattr(ctx, "ruleset", None)
        ):
            return True
        has_check = any(
            isinstance(item.get("result"), dict) and bool(item["result"].get("state"))
            for item in tool_results
        )
        if has_check:
            return False
        return self.action_mentions_node(action, node)

    def auto_resolve_current_node(
        self,
        session: Session,
        room: Room,
        member: Any,
        room_character: Any,
        tool_results: list[dict],
        check_state: str | None,
        action: str = "",
        *,
        visibility: str = "table",
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        choice: str | None = None,
    ) -> dict | None:
        """确定性节点兜底：避免真实 LLM 漏调 resolve_node 卡住剧情。"""
        if any(
            item.get("tool") == "resolve_node" and item.get("ok")
            for item in tool_results
        ):
            return None
        state = dict(
            state_override if state_override is not None else (room.state_json or {})
        )
        node_id = state.get("current_node_id")
        if not node_id or node_id in state.get("resolved_nodes", []):
            return None
        run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
        node = next(
            (
                item
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None:
            return None
        resolved_choice = str(choice or "").strip()
        if not resolved_choice and not node.get("links"):
            terminal_choices = available_ending_choices(run_sheet, state)
            if terminal_choices:
                inferred_choice = infer_ending_choice(run_sheet, state, action)
                if inferred_choice:
                    resolved_choice = inferred_choice
        ruleset, pack = self.resolve_room_ruleset(session, room)
        if not resolved_choice and not self.node_check_relevant(
            node, tool_results, ruleset=ruleset
        ):
            return None
        scene = self.repo.get_scene(session, room.id)
        if scene is None:
            return None
        from app.tools.registry import GameContext

        ctx = GameContext(
            session=session,
            room=room,
            member=member,
            room_character=room_character,
            scene=scene,
            run_sheet=run_sheet,
            ruleset=ruleset,
            pack=pack,
            action=action,
            visibility=visibility,
            state=state_override,
            scene_id=scene_id,
            shared_state=dict(room.state_json or {}),
            choice=str(choice or ""),
            agent_id="host_agent",
            phase="validate",
            confirmation_confirmed=True,
            trace_id=__import__("app.domain.trace", fromlist=["current_trace_id"]).current_trace_id(),
        )
        args = {
            "node_id": node_id,
            "outcome": check_state or "auto",
            "auto": True,
        }
        if resolved_choice:
            args["choice"] = resolved_choice
        return self.tools.execute(ctx, "resolve_node", args)

    def node_check_relevant(
        self,
        node: dict,
        tool_results: list[dict],
        *,
        ruleset: Any = None,
    ) -> bool:
        """判断本轮检定是否在正面处理当前关键节点。"""
        # recovery 是系统插入的过渡节拍：任意行动都应继续到原目的地。
        if is_recovery_node(node) or is_dynamic_node(node):
            return True
        skills: set[str] = set()
        for capability in node.get("recommended_capabilities", []) or []:
            for requirement in capability.get("any_of", []) or []:
                if requirement.get("skill"):
                    skills.add(str(requirement["skill"]))
        for item in tool_results:
            if not item.get("ok"):
                continue
            result = item.get("result")
            if not isinstance(result, dict) or not result.get("state"):
                continue
            kind = result.get("kind")
            skill = result.get("skill")
            from app.domain.rulesets.spi import is_auxiliary_check

            if is_auxiliary_check(ruleset, result):
                return True
            if not node.get("links") and kind in {
                "skill",
                "attack",
                "characteristic",
            }:
                return True
            if kind == "attack":
                if node.get("combat") or not node.get("links"):
                    return True
                continue
            if (
                kind == "characteristic"
                and node.get("combat")
                and str(skill or "") in {"str", "dex"}
            ):
                return True
            from app.domain.rulesets.spi import intent_skills_for

            intent_id = str(result.get("intent") or "")
            intent_skills = set(intent_skills_for(ruleset, intent_id))
            if intent_skills & skills:
                return True
            if skill and str(skill) in skills:
                return True
        return False

    def is_deviation(
        self,
        room: Any,
        state: dict,
        action: str,
        intent_label: str,
        node_advanced: bool,
    ) -> bool:
        """判断玩家是否明显偏离当前主线；只用于选择引导触发方式。"""
        if node_advanced:
            return False
        node_id = state.get("current_node_id")
        node = next(
            (
                item
                for item in (room.run_sheet_json or {}).get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None:
            return False
        text = (action or "").strip()
        if not text:
            return False
        phrases = (
            "离开",
            "放弃",
            "不管",
            "回去",
            "撤退",
            "逃走",
            "睡觉",
            "休息",
            "绕开",
            "无视",
            "换条路",
        )
        if any(phrase in text for phrase in phrases):
            return True
        if intent_label in {"move", "rest"}:
            if self.action_mentions_node(text, node):
                return False
            for link in node.get("links") or []:
                if any(str(keyword) in text for keyword in link.get("keywords") or []):
                    return False
            return True
        return False

    @staticmethod
    def action_mentions_node(action: str, node: dict) -> bool:
        """用节点标题片段判断玩家是否明确在描述当前节点。"""
        import re

        title = str(node.get("title") or "").strip()
        if not title:
            return False
        segments = [part for part in re.split(r"[的与和·\s]+", title) if len(part) >= 2]
        return any(segment in action for segment in (segments or [title]))
