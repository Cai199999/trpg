"""对局主持 Agent 的回合结算与回滚服务（Stage 3 拆分）。

负责：
- 回合前后快照的捕获与恢复（无效回合完整回滚）；
- 无效回合诊断记录与 LLM 错误归类/提示文案；
- 回合进度标签、检定四态、NPC 信任增量等结算读模型；
- 候选路径快照、效果链/A2A 链提取与重复行动记忆。

不调用 LLM，不写库表结构；由 GameService 委托，状态读写仍走 repo。
"""

from __future__ import annotations

import copy
import time
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.application.narration_service import NarrationService
from app.domain.rulesets.states import aggregate_states
from app.domain.story_graph import link_eligible
from app.infrastructure.db.models import Event, ItemInstance, Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository


class TurnSettlementService:
    def __init__(self, repo: GameRepository) -> None:
        self.repo = repo

    # ------------------------------------------------------------------
    # LLM 错误归类与文案
    # ------------------------------------------------------------------
    @staticmethod
    def llm_error_kind(error: str) -> str:
        """把上游错误归纳成可展示的类别，不把 API 细节直接给玩家。"""
        text = str(error or "")
        lowered = text.lower()
        if "llm_budget_exceeded" in lowered or "预算已超限" in text:
            return "budget"
        if (
            "402" in text
            or "payment required" in lowered
            or "insufficient" in lowered
            or "quota" in lowered
        ):
            return "quota"
        if (
            "401" in text
            or "403" in text
            or "unauthorized" in lowered
            or "invalid api key" in lowered
        ):
            return "auth"
        if "timeout" in lowered or "timed out" in lowered:
            return "timeout"
        if "429" in text or "rate limit" in lowered:
            return "rate_limit"
        return "unavailable"

    @staticmethod
    def llm_error_text(kind: str, *, used_preset: bool = False) -> str:
        reason = {
            "quota": "模型额度不足（402）",
            "auth": "模型鉴权失败，请检查 API Key",
            "timeout": "模型响应超时（已自动重试）",
            "rate_limit": "模型请求过于频繁（429，已自动重试）",
            "budget": "模型调用预算已超限（已拒绝本次调用）",
            "unavailable": "模型服务暂时不可用",
        }.get(kind, "模型服务暂时不可用")
        if used_preset:
            return f"{reason}，已改用模组预设开场；充值后恢复 AI 叙事。"
        return (
            f"{reason}，本回合没有生成叙事；本回合不计入剧情时间，可直接重新描述行动。"
        )

    # ------------------------------------------------------------------
    # 回合快照与无效回合回滚
    # ------------------------------------------------------------------
    def capture_snapshot(self, session: Session, room: Room) -> dict[str, Any]:
        characters = []
        for row in session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all():
            characters.append(
                {
                    "id": row.id,
                    "state_json": copy.deepcopy(row.state_json),
                    "snapshot_json": copy.deepcopy(row.snapshot_json),
                    "story_injection": row.story_injection,
                    "approval_status": row.approval_status,
                }
            )
        items = []
        for item in session.scalars(
            select(ItemInstance).where(ItemInstance.room_id == room.id)
        ).all():
            items.append(
                {
                    "id": item.id,
                    "owner_profile_id": item.owner_profile_id,
                    "owner_member_id": getattr(item, "owner_member_id", None),
                    "container": item.container,
                    "item_type": item.item_type,
                    "name": item.name,
                    "description": item.description,
                    "uses_remaining": item.uses_remaining,
                    "effects_json": copy.deepcopy(item.effects_json or []),
                    "visibility": item.visibility,
                    "node_id": item.node_id,
                    "clue_id": item.clue_id,
                    "source_type": item.source_type,
                    "source_id": item.source_id,
                    "status": item.status,
                    "created_at": item.created_at,
                    "updated_at": item.updated_at,
                }
            )
        scene = self.repo.get_scene(session, room.id)
        return {
            "event_seq": int(room.last_event_seq or 0),
            "state_json": copy.deepcopy(room.state_json or {}),
            "status": room.status,
            "started_at": room.started_at,
            "ended_at": room.ended_at,
            "characters": characters,
            "items": items,
            "scene_json": copy.deepcopy(scene.scene_json) if scene else None,
            "scene_version": scene.version if scene else None,
        }

    def restore_snapshot(
        self, session: Session, room: Room, snapshot: dict[str, Any] | None
    ) -> None:
        if not snapshot:
            return
        event_seq = int(snapshot.get("event_seq") or 0)
        session.execute(
            delete(Event).where(
                Event.room_id == room.id, Event.seq > event_seq
            )
        )
        room.last_event_seq = event_seq
        self.repo.update_state(session, room, snapshot.get("state_json") or {})
        room.status = str(snapshot.get("status") or room.status)
        room.started_at = snapshot.get("started_at")
        room.ended_at = snapshot.get("ended_at")
        for row in snapshot.get("characters") or []:
            char = session.get(RoomCharacter, int(row["id"]))
            if char is None:
                continue
            char.state_json = copy.deepcopy(row.get("state_json"))
            char.snapshot_json = copy.deepcopy(row.get("snapshot_json"))
            char.story_injection = str(row.get("story_injection") or "story_agent")
            char.approval_status = str(row.get("approval_status") or "approved")
        existing_items = {
            item.id: item
            for item in session.scalars(
                select(ItemInstance).where(ItemInstance.room_id == room.id)
            ).all()
        }
        snapshot_items = list(snapshot.get("items") or [])
        keep_ids = {int(row["id"]) for row in snapshot_items}
        for item_id, item in existing_items.items():
            if item_id not in keep_ids:
                session.delete(item)
        for row in snapshot_items:
            item_id = int(row["id"])
            item = existing_items.get(item_id)
            if item is None:
                item = ItemInstance(id=item_id, room_id=room.id)
                session.add(item)
            for key, value in row.items():
                if key in {"id", "room_id"}:
                    continue
                setattr(item, key, copy.deepcopy(value))
        scene = self.repo.get_scene(session, room.id)
        if scene is not None and snapshot.get("scene_json") is not None:
            scene.scene_json = copy.deepcopy(snapshot.get("scene_json"))
            if snapshot.get("scene_version") is not None:
                scene.version = int(snapshot["scene_version"])
        session.flush()

    def append_invalid_turn_records(
        self,
        session: Session,
        room: Room,
        *,
        turn_id: str,
        phase: str,
        error: str,
        error_kind: str,
        visibility: str = "table",
    ) -> None:
        self.repo.append_event(
            session,
            room,
            "system.message",
            "system",
            visibility,
            "system",
            None,
            {
                "text": self.llm_error_text(error_kind or "unavailable"),
                "error_kind": error_kind,
                "turn_id": turn_id,
                "invalid_turn": True,
            },
        )
        self.repo.append_event(
            session,
            room,
            "turn.invalid",
            "dm",
            "dm",
            "system",
            None,
            {
                "phase": phase,
                "error_kind": error_kind,
                "reason": str(error or "")[:300],
                "turn_id": turn_id,
            },
            canon=False,
        )
        self.repo.append_event(
            session,
            room,
            "llm.fallback",
            "system",
            "dm",
            "system",
            None,
            {
                "phase": "action" if phase == "plan" else phase,
                "plan_error": error if phase == "plan" else None,
                "narrate_error": error if phase == "narrate" else None,
                "error_kind": error_kind,
                "invalid_turn": True,
            },
            canon=False,
        )

    # ------------------------------------------------------------------
    # 回合结算读模型
    # ------------------------------------------------------------------
    @staticmethod
    def extract_check_state(tool_results: list[dict]) -> tuple[str | None, str]:
        """从工具结果中提取检定四态；多检定取最坏状态作为叙事基调。"""
        states: list[str] = []
        details: list[str] = []
        for item in tool_results:
            result = item.get("result")
            if not isinstance(result, dict):
                continue
            # npc_talk 把检定结果嵌在 result.check 里；其他工具直接返回 state。
            check = result.get("check")
            if not isinstance(check, dict):
                check = result
            state = check.get("state")
            detail = check.get("detail")
            if detail:
                details.append(str(detail))
            # 伴随检定不覆盖本轮主线检定的成败（由规则集在结果中声明）。
            if state and not bool(check.get("auxiliary_check")):
                states.append(str(state))
        return aggregate_states(states), "；".join(details)

    @staticmethod
    def npc_trust_delta(tool_results: list[dict]) -> int:
        """累计本回合 NPC 交涉带来的信任变化，用于区分“有收获”和空转。"""
        delta = 0
        for item in tool_results:
            if item.get("tool") != "npc_talk" or not item.get("ok"):
                continue
            result = item.get("result")
            if not isinstance(result, dict):
                continue
            try:
                delta += int(result.get("trust_after", 0)) - int(
                    result.get("trust_before", 0)
                )
            except (TypeError, ValueError):
                continue
        return delta

    @staticmethod
    def turn_progress(
        *,
        node_advanced: bool,
        ending_reached: bool,
        clues_gained: list[str],
        npc_trust_delta: int,
        check_state: str | None,
        fallback: bool,
        beat_progress: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把一回合压成玩家可读的进度标签，供消息气泡与诊断复用。

        目的不是改规则，而是让“没有推进关键节点”的调查/交谈回合
        也能被明确识别为有收获，避免玩家误以为自己卡住。
        """
        base = {
            "node_advanced": node_advanced,
            "clues_gained": list(clues_gained),
            "npc_trust_delta": int(npc_trust_delta),
            "check_state": check_state,
            "fallback": bool(fallback),
        }
        if fallback:
            return {**base, "status": "fallback", "label": "模型未响应"}
        clue_suffix = f" · 线索+{len(clues_gained)}" if clues_gained else ""
        # 结局可能挂在当前节点上而不改变 current_node，因此不能要求 node_advanced。
        if ending_reached:
            return {**base, "status": "ending", "label": "抵达结局" + clue_suffix}
        if node_advanced:
            return {**base, "status": "node", "label": "剧情推进" + clue_suffix}
        if beat_progress:
            return {
                **base,
                "status": "node",
                "label": (
                    f"场景推进 {beat_progress.get('beats_done')}/"
                    f"{beat_progress.get('beats_required')}" + clue_suffix
                ),
            }
        if clues_gained:
            return {**base, "status": "clue", "label": f"获得线索 ×{len(clues_gained)}"}
        if npc_trust_delta > 0:
            return {**base, "status": "npc", "label": "NPC 信任提升"}
        if check_state == "critical_success":
            return {**base, "status": "check", "label": "大成功"}
        if check_state == "success":
            return {**base, "status": "check", "label": "检定成功"}
        if check_state in {"failure", "critical_failure"}:
            return {**base, "status": "cost", "label": "检定失败"}
        return {**base, "status": "flavor", "label": "氛围互动"}

    def track_progress(
        self,
        session: Session,
        room: Room,
        previous_node_id: str | None,
        *,
        productive: bool = False,
    ) -> None:
        """维护卡关计时：节点推进则归零，否则累计交互轮次。"""
        state = dict(room.state_json or {})
        now = time.time()
        state.setdefault("last_progress_at", now)
        state.setdefault("turns_since_progress", 0)
        state.setdefault("last_hint_at", 0.0)
        current_node_id = state.get("current_node_id")
        if room.status == "ended" or current_node_id != previous_node_id or productive:
            state["last_progress_at"] = now
            state["turns_since_progress"] = 0
            state["last_hint_at"] = 0.0
            state.pop("pending_hint", None)
            # 节点推进后引导尝试从零开始；旧节点的计数不再参与诊断。
            state["guide_attempts"] = {}
            state["guide_last"] = {}
            state["guide_alerted"] = {}
        else:
            state["turns_since_progress"] = (
                int(state.get("turns_since_progress", 0)) + 1
            )
        self.repo.update_state(session, room, state)

    # ------------------------------------------------------------------
    # 诊断快照辅助
    # ------------------------------------------------------------------
    @staticmethod
    def routing_snapshot(
        run_sheet: dict[str, Any],
        state: dict[str, Any],
        previous_node_id: str | None,
        action: str,
        outcome: str | None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """只读快照：当前节点的候选路径与前置条件是否满足。"""
        if not previous_node_id:
            return [], []
        node = next(
            (
                item
                for item in run_sheet.get("key_nodes", [])
                if item.get("id") == previous_node_id
            ),
            None,
        )
        if node is None:
            return [], []
        candidates: list[dict[str, Any]] = []
        preconditions: list[dict[str, Any]] = []
        for link in node.get("links") or []:
            to = link.get("to")
            if not to:
                continue
            eligible = (
                link_eligible(link, state, outcome or "", action)
                if outcome is not None
                else None
            )
            entry = {
                "to": to,
                "kind": link.get("kind"),
                "condition": link.get("condition"),
                "keywords": list(link.get("keywords") or []),
                "eligible": eligible,
            }
            candidates.append(entry)
            preconditions.append(
                {
                    "to": to,
                    "condition": link.get("condition"),
                    "keywords": list(link.get("keywords") or []),
                    "exclude_keywords": list(link.get("exclude_keywords") or []),
                    "eligible": eligible,
                }
            )
        return candidates, preconditions

    @staticmethod
    def effect_chain_from_tool_results(
        tool_results: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """从工具结果里提取“提议 → 裁决”链，供调试快照归档。"""
        chain: list[dict[str, Any]] = []
        for call in tool_results or []:
            if not isinstance(call, dict):
                continue
            result = call.get("result")
            if not isinstance(result, dict):
                continue
            proposal = result.get("proposal")
            verdict = result.get("verdict")
            if not proposal and not verdict:
                continue
            chain.append(
                {
                    "tool": call.get("tool"),
                    "ok": bool(call.get("ok")),
                    "proposal": proposal if isinstance(proposal, dict) else {},
                    "verdict": verdict if isinstance(verdict, dict) else {},
                }
            )
        return chain

    @staticmethod
    def a2a_chain_from_tool_results(
        tool_results: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """收集同步 A2A 调用的请求/响应/反馈；异步任务看 a2a.* 事件。"""
        chain: list[dict[str, Any]] = []
        for call in tool_results or []:
            if not isinstance(call, dict):
                continue
            result = call.get("result")
            if not isinstance(result, dict):
                continue
            a2a = result.get("a2a")
            if isinstance(a2a, dict):
                chain.append(a2a)
            elif isinstance(a2a, list):
                chain.extend(item for item in a2a if isinstance(item, dict))
        return chain

    def previous_attempt(
        self, state: dict[str, Any], node_id: str | None, action: str
    ) -> str | None:
        """同一节点内，只要之前真的掷过骰，就拦截相似理由的重复尝试。"""
        if not node_id:
            return None
        attempts = state.get("node_attempts") or {}
        if not isinstance(attempts, dict):
            return None
        entries = attempts.get(node_id)
        if isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list):
            return None
        for entry in reversed(entries):
            if not isinstance(entry, dict):
                continue
            if not entry.get("had_check") or not entry.get("narration"):
                continue
            if NarrationService.actions_similar(
                action, str(entry.get("action", ""))
            ):
                return str(entry["narration"])
        return None

    @staticmethod
    def remember_attempt(
        state: dict[str, Any],
        node_id: str | None,
        action: str,
        narration: str,
        had_check: bool,
    ) -> None:
        if not node_id or not had_check:
            return
        attempts = state.get("node_attempts") or {}
        if not isinstance(attempts, dict):
            attempts = {}
        entries = attempts.get(node_id) or []
        if isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list):
            entries = []
        entries = list(entries)
        entries.append(
            {
                "action": action,
                "narration": narration,
                "had_check": True,
            }
        )
        # 只保留同一节点最近几次检定，避免状态无限增长。
        attempts[node_id] = entries[-8:]
        state["node_attempts"] = attempts
