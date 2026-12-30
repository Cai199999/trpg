"""对局主持 Agent 的行动回合编排服务（Stage 3 拆分）。

负责：
- 同房间行动串行化：进程内锁、数据库租约与装饰器；
- 规划工具的延迟执行编排（先执行普通工具，再发放线索，最后校验 resolve_node）；
- 叙事上下文组装辅助（新道具、结局信息、钩子后果、节点失败代价）。

不调用 LLM；由 GameService 委托，数据库事务边界仍由 GameService 控制。
"""

from __future__ import annotations

import os
import secrets
import socket
import threading
from functools import wraps
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import Event, Room, RoomActionLock, utcnow

_ROOM_ACTION_LOCKS: dict[int, threading.Lock] = {}
_ROOM_ACTION_LOCKS_GUARD = threading.Lock()


def _room_action_lock(room_id: int) -> threading.Lock:
    """同房间行动串行化；单进程内防止双击/重复提交造成状态竞态。"""
    with _ROOM_ACTION_LOCKS_GUARD:
        return _ROOM_ACTION_LOCKS.setdefault(int(room_id), threading.Lock())


def _action_lock_owner() -> str:
    return (
        f"{socket.gethostname()}:{os.getpid()}:"
        f"{threading.get_ident()}:{secrets.token_hex(4)}"
    )


def _as_utc(value):
    if value is not None and getattr(value, "tzinfo", None) is None:
        from datetime import timezone

        return value.replace(tzinfo=timezone.utc)
    return value


def _acquire_db_action_lock(room_id: int, owner: str) -> bool:
    """数据库租约：多进程/多实例下同一房间只允许一个行动。

    行锁 + 唯一主键；进程崩溃后租约到期可被抢占。
    """
    from datetime import timedelta

    from app.infrastructure.db.session import db_session

    ttl = max(10, int(settings.action_lock_ttl_seconds))
    now = utcnow()
    with db_session() as session:
        row = session.get(RoomActionLock, int(room_id), with_for_update=True)
        if row is None:
            session.add(
                RoomActionLock(
                    room_id=int(room_id),
                    owner=owner,
                    expires_at=now + timedelta(seconds=ttl),
                    acquired_at=now,
                )
            )
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                return False
            return True
        expires = _as_utc(row.expires_at)
        if row.owner == owner or expires is None or expires <= now:
            row.owner = owner
            row.expires_at = now + timedelta(seconds=ttl)
            row.acquired_at = now
            return True
        return False


def _release_db_action_lock(room_id: int, owner: str) -> None:
    from app.infrastructure.db.session import db_session

    try:
        with db_session() as session:
            row = session.get(RoomActionLock, int(room_id))
            if row is not None and row.owner == owner:
                session.delete(row)
    except Exception:
        # 释放失败由 TTL 兜底，不能把成功的行动变成接口错误。
        pass


def _serialized_room_action(func):
    """同一房间同一时间只处理一个行动/作答。

    进程内锁防同进程并发；数据库租约防多进程/多实例并发。
    """

    @wraps(func)
    def wrapper(self, session_id: int, *args, **kwargs):
        lock = _room_action_lock(session_id)
        if not lock.acquire(blocking=False):
            raise GameError(
                "ACTION_IN_PROGRESS",
                "上一条行动还在处理中，请稍候再试",
                409,
            )
        owner = _action_lock_owner()
        db_acquired = False
        try:
            if not _acquire_db_action_lock(session_id, owner):
                raise GameError(
                    "ACTION_IN_PROGRESS",
                    "上一条行动还在处理中，请稍候再试",
                    409,
                )
            db_acquired = True
            return func(self, session_id, *args, **kwargs)
        finally:
            if db_acquired:
                _release_db_action_lock(session_id, owner)
            lock.release()

    return wrapper


class ActionTurnService:
    def __init__(
        self,
        repo: Any,
        tools: Any,
        *,
        require_room: Callable[..., Any],
        select_action_member: Callable[..., Any],
        member_character: Callable[..., Any],
        resolve_room_ruleset: Callable[..., Any],
        tool_context: Callable[..., Any],
        trace_tool_call: Callable[..., Any],
        dedupe_check_calls: Callable[..., Any],
        can_resolve_node: Callable[..., Any],
    ) -> None:
        self.repo = repo
        self.tools = tools
        self.require_room = require_room
        self.select_action_member = select_action_member
        self.member_character = member_character
        self.resolve_room_ruleset = resolve_room_ruleset
        self.tool_context = tool_context
        self.trace_tool_call = trace_tool_call
        self.dedupe_check_calls = dedupe_check_calls
        self.can_resolve_node = can_resolve_node

    @staticmethod
    def _tool_summary(tool: str, tool_result: dict[str, Any]) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "tool": tool,
            "ok": bool(tool_result.get("ok")),
            "result": tool_result.get("result"),
            "error": tool_result.get("error"),
        }
        if isinstance(tool_result.get("policy"), dict):
            summary["policy"] = tool_result["policy"]
        if tool_result.get("code"):
            summary["code"] = tool_result["code"]
        if tool_result.get("idempotent_replay"):
            summary["idempotent_replay"] = True
        return summary

    def execute_planned_tools(
        self,
        session_id: int,
        profile_id: int | None,
        plan: Any,
        text: str,
        turn_id: str,
        *,
        visibility: str = "table",
        member_id: int | None = None,
        state_override: dict[str, Any] | None = None,
        scene_id: str = "main",
        rollback_on_all_failed: bool = False,
        choice: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """执行一轮规划的工具；可选在全部失败时回滚，供规划重试使用。"""
        from app.infrastructure.db.session import db_session

        tool_results: list[dict] = []
        with db_session() as session:
            room = self.require_room(session, session_id)
            member = self.select_action_member(
                session, room, profile_id, member_id
            )
            actor_character = self.member_character(session, room, member)
            ruleset, pack = self.resolve_room_ruleset(session, room)
            ctx = self.tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                actor_character,
                action=text,
                turn_id=turn_id,
                visibility=visibility,
                state_override=state_override,
                scene_id=scene_id,
            )
            ctx.choice = str(choice or "")
            deferred_resolves: list[dict] = []
            deferred_clues: list[tuple[str, dict]] = []
            from app.tools.policy import visible_tool_names

            allowed_tools = visible_tool_names(
                list(ruleset.tool_specs(pack=pack)),
                agent_id=str(getattr(ctx, "agent_id", "host_agent")),
            )
            tool_calls = self.dedupe_check_calls(plan.tool_calls, ctx)
            filtered_calls: list[dict[str, Any]] = []
            for call in tool_calls:
                tool_name = str(call.get("tool", ""))
                if tool_name in allowed_tools:
                    filtered_calls.append(call)
                    continue
                # 规划器仍可能受上下文惯性调用当前规则未开放的工具；
                # 执行前裁剪并留下诊断事件，避免每轮重复产生失败工具错误。
                self.repo.append_event(
                    session,
                    room,
                    "plan.unsupported_tool",
                    "dm",
                    "dm",
                    "system",
                    None,
                    {
                        "tool": tool_name,
                        "ruleset_id": ruleset.descriptor.id,
                        "turn_id": turn_id,
                    },
                    canon=False,
                )
            tool_calls = filtered_calls
            for call in tool_calls:
                tool = str(call.get("tool", ""))
                args = call.get("args", {}) or {}
                if tool == "resolve_node":
                    # 节点结算要等其他检定结果出来后再校验，避免 LLM 提前推进。
                    deferred_resolves.append(args)
                    continue
                if tool == "discover_clue":
                    # 线索发放必须在检定结果之后执行，失败回合不能先拿线索。
                    deferred_clues.append((tool, args))
                    continue
                tool_result = self.tools.execute(ctx, tool, args)
                summary = self._tool_summary(tool, tool_result)
                tool_results.append(summary)
                ctx.turn_tools.append(summary)
                self.trace_tool_call(
                    session,
                    room,
                    tool,
                    args,
                    tool_result,
                    phase="execute",
                    turn_id=turn_id,
                )
                if not tool_result.get("ok"):
                    # 工具失败是引擎内部问题，只写 DM/诊断，不向玩家弹报错；
                    # 叙事继续按可用结果推进，必要时由重规划兜底。
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "text": f"工具 {tool} 失败：{tool_result.get('error', '未知错误')}",
                            "tool_error": True,
                        },
                    )
            for tool, args in deferred_clues:
                tool_result = self.tools.execute(ctx, tool, args)
                summary = self._tool_summary(tool, tool_result)
                tool_results.append(summary)
                ctx.turn_tools.append(summary)
                self.trace_tool_call(
                    session,
                    room,
                    tool,
                    args,
                    tool_result,
                    phase="deferred_clue",
                    turn_id=turn_id,
                )
                if not tool_result.get("ok"):
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "text": f"工具 {tool} 失败：{tool_result.get('error', '未知错误')}",
                            "tool_error": True,
                        },
                    )
            for index, args in enumerate(deferred_resolves):
                # 多拍场景每回合最多推进一拍：同一回合重复 resolve_node 只取第一次。
                if index > 0:
                    continue
                node_id = str(args.get("node_id", ""))
                if not self.can_resolve_node(ctx, node_id, tool_results, text):
                    continue
                tool_result = self.tools.execute(ctx, "resolve_node", args)
                summary = self._tool_summary("resolve_node", tool_result)
                tool_results.append(summary)
                ctx.turn_tools.append(summary)
                self.trace_tool_call(
                    session,
                    room,
                    "resolve_node",
                    args,
                    tool_result,
                    phase="deferred",
                    turn_id=turn_id,
                )
                if not tool_result.get("ok"):
                    self.repo.append_event(
                        session,
                        room,
                        "system.message",
                        "dm",
                        "dm",
                        "system",
                        None,
                        {
                            "text": "工具 resolve_node 失败："
                            f"{tool_result.get('error', '未知错误')}",
                            "tool_error": True,
                        },
                    )
            rolled_back = False
            if (
                rollback_on_all_failed
                and tool_results
                and not any(result.get("ok") for result in tool_results)
            ):
                session.rollback()
                rolled_back = True
        return tool_results, rolled_back

    # ------------------------------------------------------------------
    # 叙事上下文组装辅助
    # ------------------------------------------------------------------
    @staticmethod
    def collect_new_items(
        session: Session, room: Room, turn_id: str
    ) -> list[dict[str, Any]]:
        """收集本回合通过 item.created 事件创建的道具摘要。"""
        new_items: list[dict[str, Any]] = []
        if not turn_id:
            return new_items
        item_events = session.scalars(
            select(Event)
            .where(
                Event.room_id == room.id,
                Event.type == "item.created",
            )
            .order_by(Event.seq)
        ).all()
        for item_event in item_events:
            payload = item_event.payload_json or {}
            if str(payload.get("turn_id") or "") != turn_id:
                continue
            item_data = payload.get("item")
            if not isinstance(item_data, dict):
                continue
            new_items.append(
                {
                    "id": item_data.get("id"),
                    "name": str(item_data.get("name") or ""),
                    "description": str(item_data.get("description") or "")[:160],
                    "container": str(item_data.get("container") or ""),
                    "uses_remaining": item_data.get("uses_remaining"),
                    "effects": list(item_data.get("effects") or []),
                }
            )
        return new_items

    @staticmethod
    def ending_context(state: dict[str, Any]) -> dict[str, Any] | None:
        """结局已达成时组装叙事阶段所需的结局上下文。"""
        ending_id = state.get("ending_id")
        if not ending_id:
            return None
        return {
            "id": ending_id,
            "title": state.get("ending_title", ""),
            "kind": state.get("ending_kind", ""),
            "source": state.get("ending_source", ""),
            "summary": state.get("ending", ""),
            "epilogue": state.get("ending_epilogue", ""),
            "outcome": state.get("ending_outcome", ""),
            "outcome_source": state.get("ending_outcome_source", ""),
            "check_result": state.get("ending_check_result", ""),
            "choice": state.get("ending_choice", ""),
            "choice_id": state.get("ending_choice_id"),
            "choice_source": state.get("ending_choice_source", ""),
            "choice_label": state.get("ending_choice_label", ""),
            "choice_narrative": state.get("ending_choice_narrative", ""),
        }

    @staticmethod
    def apply_hook_followups(
        context: dict[str, Any], hook_followups: list[dict[str, Any]]
    ) -> None:
        if not hook_followups:
            return
        context["hook_followups"] = [
            {
                "event_id": item.get("event_id"),
                "field": item.get("field"),
                "value": item.get("value"),
                "text": item.get("text"),
            }
            for item in hook_followups
        ]

    @staticmethod
    def resolve_payload(tool_results: list[dict[str, Any]]) -> dict[str, Any]:
        """取本回合成功 resolve_node 的结果；自动兜底结果也在其中。"""
        resolve_tool = next(
            (
                item
                for item in tool_results or []
                if item.get("tool") == "resolve_node" and item.get("ok")
            ),
            None,
        )
        payload = (resolve_tool or {}).get("result") or {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def apply_resolve_context(
        context: dict[str, Any], tool_results: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """把 resolve_node 的失败代价与结局选择要求写入叙事上下文。"""
        payload = ActionTurnService.resolve_payload(tool_results)
        if payload.get("failure_consequence"):
            context["keeper_consequence"] = payload["failure_consequence"]
        if payload.get("needs_choice"):
            context["ending_choice_required"] = True
            context["terminal_wait"] = dict(payload.get("terminal_wait") or {})
            if payload.get("ending_choices"):
                context["ending_choices_update"] = list(
                    payload.get("ending_choices") or []
                )
        return payload
