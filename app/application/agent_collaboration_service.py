"""多 Agent 协作运行时服务（P2-1）。

统一承接 Agent 间 A2A 调用：
- 校验 a2a.message.v2 消息契约；
- 按角色策略 enforce 单写者/只读观察者边界（只读 Agent 不得 mutates_state）；
- 按 visibility + 角色执行统一上下文投影，越权可见性直接拒绝；
- A2ALoopGuard 拦截调用环/重复在途请求/跳数与超时；
- 执行 executor 并落 `a2a.requested` / `a2a.responded` 事件（携带 schema/协议/
  trace/priority/hop/depth/read_only 元数据），与 Trace/用量账本一致。
"""

from __future__ import annotations

import copy
import time
from typing import Any, Callable

from app.domain.agent_collaboration import (
    A2A_MESSAGE_SCHEMA_VERSION,
    COLLABORATION_PROTOCOL_VERSION,
    A2ACollaborationError,
    A2ALoopGuard,
    AgentMessage,
    collaboration_policy_payload,
    new_message,
    normalize_agent_id,
    project_context_for_agent,
    projection_metadata,
    role_policy,
)
from app.domain.trace import trace_scope
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


class AgentCollaborationService:
    def __init__(self, guard: A2ALoopGuard | None = None) -> None:
        self.guard = guard or A2ALoopGuard()

    @staticmethod
    def _coerce_message(message: AgentMessage | dict[str, Any]) -> AgentMessage:
        if isinstance(message, AgentMessage):
            message.validate()
            return message
        return AgentMessage.from_dict(dict(message or {}))

    @staticmethod
    def check_boundaries(message: AgentMessage) -> dict[str, Any]:
        policy = role_policy(message.to_agent)
        if message.mutates_state and not policy.state_writer:
            raise A2ACollaborationError(
                "A2A_PERMISSION_DENIED",
                f"只读 Agent {policy.agent_id} 不能执行 mutates_state 任务：{message.task}",
                403,
            )
        if message.visibility not in policy.allowed_visibilities:
            raise A2ACollaborationError(
                "A2A_VISIBILITY_DENIED",
                f"Agent {policy.agent_id} 无权使用 {message.visibility} 可见性",
                403,
            )
        return projection_metadata(policy.agent_id, visibility=message.visibility)

    @staticmethod
    def project_message(
        message: AgentMessage,
        *,
        play_mode: str = "roleplay",
        story_injection: str = "story_agent",
        hidden_terms: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """生成仅供目标 Agent 看到的投影消息（不修改原消息）。"""
        projected_payload = project_context_for_agent(
            message.to_agent,
            message.payload,
            visibility=message.visibility,
            play_mode=play_mode,
            story_injection=story_injection,
            hidden_terms=hidden_terms or (),
        )
        projected = copy.deepcopy(message)
        projected.payload = projected_payload
        policy = role_policy(message.to_agent)
        projected.read_only = not policy.state_writer
        projected.priority = int(
            message.priority
            or projected.priority
            or policy.default_priority
        )
        return projected.to_dict()

    @staticmethod
    def _resolve_room_id(
        message: AgentMessage, room_id: int | None
    ) -> int | None:
        if room_id is not None:
            return int(room_id)
        raw = message.payload.get("room_id")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                return None
        from app.domain.trace import current_trace_context

        trace = current_trace_context()
        return trace.room_id if trace is not None else None

    @staticmethod
    def _record_event(
        room_id: int | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> int | None:
        if not room_id:
            return None
        try:
            with db_session() as session:
                room = session.get(Room, int(room_id))
                if room is None:
                    return None
                from app.domain.trace import current_trace_context

                trace = current_trace_context()
                if trace is not None and trace.trace_id:
                    payload = dict(payload)
                    payload.setdefault("trace_id", trace.trace_id)
                event = GameRepository().append_event(
                    session,
                    room,
                    event_type,
                    "system",
                    "dm",
                    "system",
                    None,
                    payload,
                    canon=False,
                )
                return int(event.seq)
        except Exception:  # noqa: BLE001 - A2A 观测写失败不阻断协作调用
            return None

    def execute(
        self,
        message: AgentMessage | dict[str, Any],
        executor: Callable[[AgentMessage], Any],
        *,
        room_id: int | None = None,
        record_events: bool = True,
        play_mode: str = "roleplay",
        story_injection: str = "story_agent",
        hidden_terms: list[str] | tuple[str, ...] | None = None,
        raise_on_error: bool = True,
    ) -> dict[str, Any]:
        """在契约/权限/投影/循环保护下执行一次 A2A 协作调用。"""
        msg = self._coerce_message(message)
        meta = self.check_boundaries(msg)
        projected_dict = self.project_message(
            msg,
            play_mode=play_mode,
            story_injection=story_injection,
            hidden_terms=hidden_terms,
        )
        projected = AgentMessage.from_dict(projected_dict)
        resolved_room_id = self._resolve_room_id(msg, room_id)
        base_event = {
            "schema_version": A2A_MESSAGE_SCHEMA_VERSION,
            "protocol_version": COLLABORATION_PROTOCOL_VERSION,
            "projection_protocol_version": meta["protocol_version"],
            "message_id": msg.message_id,
            "trace_id": msg.trace_id,
            "request_id": msg.request_id,
            "from_agent": normalize_agent_id(msg.from_agent),
            "to_agent": normalize_agent_id(msg.to_agent),
            "task": msg.task,
            "visibility": msg.visibility,
            "priority": int(projected.priority or 0),
            "hop_count": int(msg.hop_count or 0),
            "max_hops": int(msg.max_hops or 6),
            "parent_message_id": msg.parent_message_id,
            "read_only": bool(projected.read_only),
            "mutates_state": bool(msg.mutates_state),
            "state_writer": bool(meta["state_writer"]),
        }
        started = time.perf_counter()
        with trace_scope(
            trace_id=msg.trace_id,
            request_id=msg.request_id,
            room_id=resolved_room_id,
            source=f"a2a:{msg.task}",
        ):
            # 循环/死锁/超时保护：在发起 executor 前抛出并拦截。
            call = self.guard.enter(projected)
            requested_seq = (
                self._record_event(
                    resolved_room_id,
                    "a2a.requested",
                    {**base_event, "depth": call.depth, "input": projected.payload},
                )
                if record_events
                else None
            )
            try:
                raw_result = executor(projected)
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
            except Exception as exc:
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                error_payload = {
                    **base_event,
                    "depth": call.depth,
                    "status": "failed",
                    "error_code": getattr(exc, "code", type(exc).__name__),
                    "error_message": str(exc)[:500],
                    "latency_ms": latency_ms,
                }
                if record_events:
                    self._record_event(
                        resolved_room_id, "a2a.responded", error_payload
                    )
                self.guard.exit(call)
                if raise_on_error:
                    raise
                return {
                    "schema_version": A2A_MESSAGE_SCHEMA_VERSION,
                    "status": "failed",
                    "error": error_payload,
                    "depth": call.depth,
                    "latency_ms": latency_ms,
                    "trace_id": msg.trace_id,
                }

            usage = {}
            status = "ok"
            output = raw_result
            if isinstance(raw_result, dict):
                usage = dict(raw_result.get("usage") or {})
                output_status = str(raw_result.get("status") or "ok")
                if output_status in {"error", "failed"}:
                    status = "failed"
            response_event = {
                **base_event,
                "depth": call.depth,
                "status": status,
                "latency_ms": latency_ms,
                "usage": usage,
                "output": raw_result,
            }
            response_seq = (
                self._record_event(
                    resolved_room_id, "a2a.responded", response_event
                )
                if record_events
                else None
            )
            self.guard.exit(call)
        return {
            "schema_version": A2A_MESSAGE_SCHEMA_VERSION,
            "protocol_version": COLLABORATION_PROTOCOL_VERSION,
            "status": status,
            "trace_id": msg.trace_id,
            "request_id": msg.request_id,
            "message_id": msg.message_id,
            "from_agent": normalize_agent_id(msg.from_agent),
            "to_agent": normalize_agent_id(msg.to_agent),
            "task": msg.task,
            "depth": call.depth,
            "latency_ms": latency_ms,
            "projection": meta,
            "projected_message": projected.to_dict(),
            "output": raw_result,
            "event_seqs": {"requested": requested_seq, "responded": response_seq},
        }

    def execute_chain(
        self,
        messages: list[AgentMessage | dict[str, Any]],
        executor: Callable[[AgentMessage], Any],
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """顺序执行一组协作消息（共享 LoopGuard/上下文）。"""
        return [self.execute(item, executor, **kwargs) for item in messages]

    @staticmethod
    def policy_snapshot() -> dict[str, Any]:
        return collaboration_policy_payload()


def new_a2a_message(
    *,
    from_agent: str,
    to_agent: str,
    task: str,
    payload: dict[str, Any] | None = None,
    **kwargs: Any,
) -> AgentMessage:
    return new_message(
        from_agent=from_agent,
        to_agent=to_agent,
        task=task,
        payload=payload,
        **kwargs,
    )


__all__ = [
    "AgentCollaborationService",
    "A2ACollaborationError",
    "AgentMessage",
    "new_a2a_message",
]
