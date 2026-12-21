"""对局主持 Agent 的引导与拒绝恢复协调服务（Stage 3 拆分）。

负责：
- 偏离主线/卡关提示的触发判断、五级引导状态推进与事件发放；
- 引导状态快照字段压缩；
- 明确拒绝时物化 recovery 节点并记录恢复代价。

不直接在叙事里插入提示文案；由 GameService 在回合事务内委托调用。
"""

from __future__ import annotations

import copy
import time
from typing import Any

from sqlalchemy.orm import Session

from app.application.guide_policy import (
    choose_guidance_action,
    choose_guide_strategy,
    consequence_available,
    hint_text_for,
    pick_guidance_npc,
    render_guidance_action,
)
from app.application.replan_service import (
    apply_recovery_cost,
    choose_recovery_link,
    is_recovery_node,
    materialize_recovery_node,
)
from app.config import settings
from app.domain.session_overlay import effective_run_sheet, record_runtime_node
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository


class GuidanceCoordinator:
    def __init__(self, repo: GameRepository) -> None:
        self.repo = repo

    def maybe_offer_hint(
        self,
        session: Session,
        room: Room,
        *,
        deviation: bool = False,
    ) -> dict[str, Any] | None:
        """偏离主线优先，卡关时间/轮次兜底；只发提示，不改状态机。"""
        if room.status != "playing":
            return None
        state = dict(room.state_json or {})
        now = time.time()
        if "last_progress_at" not in state:
            state["last_progress_at"] = now
            state["turns_since_progress"] = 0
            state["last_hint_at"] = 0.0
            self.repo.update_state(session, room, state)
            return None
        idle_seconds = now - float(state.get("last_progress_at", now))
        turns = int(state.get("turns_since_progress", 0))
        last_hint_at = float(state.get("last_hint_at", 0.0) or 0.0)
        trigger = "deviation" if deviation else "stuck"
        # 偏离主线可以立即提示；卡关仍要求时间与轮次同时达标。
        if not deviation and (
            idle_seconds < settings.hint_idle_seconds or turns < settings.hint_turns
        ):
            return None
        if last_hint_at and now - last_hint_at < settings.hint_idle_seconds:
            return None
        node_id = state.get("current_node_id")
        node = next(
            (
                item
                for item in (room.run_sheet_json or {}).get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None or is_recovery_node(node):
            # recovery 节点的下一回合会自动前进，不需要再发卡关提示。
            return None

        pending = state.get("pending_hint") or {}
        if not isinstance(pending, dict):
            pending = {}
        pending_text = ""
        if pending.get("node_id") == node_id and pending.get("text"):
            pending_text = str(pending["text"]).strip()

        attempts = state.get("guide_attempts") or {}
        if not isinstance(attempts, dict):
            attempts = {}
        attempt = int(attempts.get(node_id) or 0)
        strategy = choose_guide_strategy(attempt, has_pending_hint=bool(pending_text))
        hint_text = hint_text_for(node, strategy, pending_text=pending_text)
        if not hint_text:
            return None
        npc = pick_guidance_npc(room.run_sheet_json, state)
        action = choose_guidance_action(
            strategy,
            npc_available=bool(npc),
            consequence_available=consequence_available(node),
        )
        rendered = render_guidance_action(action, hint_text, node=node, npc=npc)
        if not rendered:
            return None

        attempt_next = attempt + 1
        exhausted = attempt_next >= settings.guide_hint_exhausted_threshold
        attempts[node_id] = attempt_next
        state["guide_attempts"] = attempts

        guide_last = state.get("guide_last") or {}
        if not isinstance(guide_last, dict):
            guide_last = {}
        guide_last[node_id] = {
            "strategy": strategy,
            "action": action,
            "npc_id": str(npc.get("id") or "") if npc and action == "npc" else "",
            "attempt": attempt_next,
            "at": now,
            "exhausted": exhausted,
            "trigger": trigger,
        }
        state["guide_last"] = guide_last

        self.repo.append_event(
            session,
            room,
            "hint.offered",
            "table",
            "table",
            "system",
            None,
            {
                "text": rendered,
                "turns_since_progress": turns,
                "idle_seconds": round(idle_seconds, 1),
                "reason": trigger,
                "guide_trigger": trigger,
                "guide_strategy": strategy,
                "guide_action": action,
                "npc_id": (str(npc.get("id") or "") if npc and action == "npc" else ""),
                "guide_attempt": attempt_next,
            },
        )

        # 同一节点只在第一次达到阈值时告警，避免每轮重复刷事件。
        alerted = state.get("guide_alerted") or {}
        if not isinstance(alerted, dict):
            alerted = {}
        if exhausted and node_id not in alerted:
            alerted[node_id] = attempt_next
            self.repo.append_event(
                session,
                room,
                "guide.exhausted",
                "table",
                "table",
                "system",
                None,
                {
                    "node_id": node_id,
                    "attempt": attempt_next,
                    "strategy": strategy,
                    "turns_since_progress": turns,
                    "reason": "guide_attempts_exhausted",
                },
            )
        state["guide_alerted"] = alerted

        state["last_hint_at"] = now
        state.pop("pending_hint", None)
        self.repo.update_state(session, room, state)
        return {
            "node_id": node_id,
            "strategy": strategy,
            "action": action,
            "npc_id": (str(npc.get("id") or "") if npc and action == "npc" else ""),
            "attempt": attempt_next,
            "exhausted": exhausted,
            "trigger": trigger,
            "text": rendered,
        }

    @staticmethod
    def guide_fields(
        state: dict[str, Any] | None, node_id: str | None
    ) -> dict[str, Any]:
        """把内部引导状态压成快照字段；不含提示原文。"""
        state = state or {}
        attempts = state.get("guide_attempts") or {}
        if not isinstance(attempts, dict):
            attempts = {}
        guide_last = state.get("guide_last") or {}
        if not isinstance(guide_last, dict):
            guide_last = {}
        info = guide_last.get(node_id) if node_id else {}
        if not isinstance(info, dict):
            info = {}
        attempt_count = int(attempts.get(node_id) or 0) if node_id else 0
        return {
            "strategy": str(info.get("strategy") or ""),
            "attempt_count": attempt_count,
            "extra": {
                "strategy": str(info.get("strategy") or ""),
                "action": str(info.get("action") or ""),
                "npc_id": str(info.get("npc_id") or ""),
                "attempt_count": attempt_count,
                "exhausted": bool(info.get("exhausted")),
                "trigger": str(info.get("trigger") or ""),
                "turns_since_progress": int(state.get("turns_since_progress", 0) or 0),
                "last_hint_at": info.get("at"),
            },
        }

    def refusal_replan(
        self,
        session: Session,
        room: Room,
        state: dict,
        text: str,
        turn_id: str,
    ) -> dict[str, Any] | None:
        """把明确拒绝转成局部替代路线：物化 recovery 节点，保留原目标。"""
        if not settings.recovery_enabled:
            return None
        run_sheet = effective_run_sheet(room.run_sheet_json or {}, state)
        node_id = state.get("current_node_id")
        node = next(
            (
                item
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") == node_id
            ),
            None,
        )
        if node is None or is_recovery_node(node):
            return None
        recovery = choose_recovery_link(run_sheet, node, state, "auto", text)
        if recovery is None:
            return None
        sheet = copy.deepcopy(run_sheet)
        recovery_node = materialize_recovery_node(
            sheet,
            node,
            recovery,
            reason="player_refused",
            clock_min=settings.recovery_clock_min,
            max_nodes=settings.recovery_max_nodes,
            turn_id=turn_id,
        )
        if recovery_node is None:
            return None
        source_node = next(
            (
                item
                for item in sheet.get("key_nodes", [])
                if isinstance(item, dict) and item.get("id") == node_id
            ),
            {},
        )
        added_link = next(
            (
                link
                for link in (source_node.get("links") or [])
                if isinstance(link, dict) and link.get("to") == recovery_node.get("id")
            ),
            {"to": recovery_node.get("id"), "kind": "recovery"},
        )
        record_runtime_node(
            state,
            kind="recovery",
            node=recovery_node,
            source_id=str(node_id),
            link=added_link,
        )
        cost = apply_recovery_cost(state, recovery_node)
        state["current_node_id"] = recovery_node["id"]
        state["replan_count"] = int(state.get("replan_count", 0) or 0) + 1
        state["replan_log"] = (
            list(state.get("replan_log") or [])
            + [
                {
                    "node_id": node_id,
                    "mode": "recovery_node",
                    "recovery_node_id": recovery_node["id"],
                    "target_node_id": recovery["to"],
                    "reason": "player_refused",
                }
            ]
        )[-5:]
        self.repo.append_event(
            session,
            room,
            "recovery.node.created",
            "dm",
            "dm",
            "system",
            None,
            {
                "node_id": recovery_node["id"],
                "source_node_id": node_id,
                "target_node_id": recovery["to"],
                "reason": "player_refused",
                "scene_id": recovery_node.get("scene_id"),
                "cost": recovery_node["recovery"]["cost"],
                "turn_id": turn_id,
            },
            canon=True,
        )
        if cost["clock_min_delta"]:
            self.repo.append_event(
                session,
                room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": "clock_min",
                    "before": cost["clock_min_before"],
                    "after": cost["clock_min_after"],
                    "reason": "refusal_recovery_cost",
                },
                canon=True,
            )
        return {
            "triggered": True,
            "mode": "recovery_node",
            "recovery_node_id": recovery_node["id"],
            "source_node_id": node_id,
            "target_node_id": recovery["to"],
            "reason": "player_refused",
            "cost": cost,
        }
