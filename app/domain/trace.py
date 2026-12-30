"""统一 Trace 上下文（P1-4）。

`trace_id` 随 API 请求进入上下文，自动传播到 Agent Runtime、工具、事件、
调试快照、LLM 用量记录、后台 AgentJob 与 A2A 事件；使用 ContextVar 保证
并发请求/同房间串行请求互不串线。
"""

from __future__ import annotations

import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterator

TRACE_ID_MAX_LENGTH = 80
TRACE_HEADER = "X-Trace-Id"
_TRACE_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


@dataclass(frozen=True)
class TraceContext:
    trace_id: str
    request_id: str = ""
    room_id: int | None = None
    turn_id: str = ""
    profile_id: int | None = None
    source: str = "system"

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "room_id": self.room_id,
            "turn_id": self.turn_id,
            "profile_id": self.profile_id,
            "source": self.source,
        }


_TRACE_CTX: ContextVar[TraceContext | None] = ContextVar(
    "trpg_trace_context", default=None
)


def new_trace_id(prefix: str = "tr") -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]", "", str(prefix or "tr"))[:12] or "tr"
    return f"{clean}-{secrets.token_hex(8)}"


def normalize_trace_id(value: Any, *, prefix: str = "tr") -> str:
    text = str(value or "").strip()
    if text and _TRACE_PATTERN.match(text[:TRACE_ID_MAX_LENGTH]):
        return text[:TRACE_ID_MAX_LENGTH]
    return new_trace_id(prefix)


def current_trace_context() -> TraceContext | None:
    return _TRACE_CTX.get()


def current_trace_id(default: str = "") -> str:
    ctx = _TRACE_CTX.get()
    return str(ctx.trace_id) if ctx is not None else str(default)


def current_trace_dict() -> dict[str, Any]:
    ctx = _TRACE_CTX.get()
    return ctx.to_dict() if ctx is not None else {}


@contextmanager
def trace_scope(
    *,
    trace_id: str | None = None,
    request_id: str = "",
    room_id: int | None = None,
    turn_id: str = "",
    profile_id: int | None = None,
    source: str = "system",
    keep_existing: bool = False,
) -> Iterator[TraceContext]:
    """建立/覆盖当前请求 Trace 上下文；退出时恢复外层上下文。"""
    existing = _TRACE_CTX.get()
    if keep_existing and existing is not None and not trace_id:
        trace_id = existing.trace_id
        request_id = request_id or existing.request_id
        room_id = room_id if room_id is not None else existing.room_id
        turn_id = turn_id or existing.turn_id
        profile_id = profile_id if profile_id is not None else existing.profile_id
        source = source if source != "system" else existing.source
    resolved_id = normalize_trace_id(trace_id, prefix="tr")
    if trace_id and _TRACE_PATTERN.match(str(trace_id).strip()[:TRACE_ID_MAX_LENGTH]):
        resolved_id = str(trace_id).strip()[:TRACE_ID_MAX_LENGTH]
    context = TraceContext(
        trace_id=resolved_id,
        request_id=str(request_id or "")[:80],
        room_id=int(room_id) if room_id is not None else None,
        turn_id=str(turn_id or "")[:64],
        profile_id=int(profile_id) if profile_id is not None else None,
        source=str(source or "system")[:32],
    )
    token = _TRACE_CTX.set(context)
    try:
        yield context
    finally:
        _TRACE_CTX.reset(token)


def update_trace_context(
    *,
    room_id: int | None = None,
    turn_id: str | None = None,
    profile_id: int | None = None,
    request_id: str | None = None,
    source: str | None = None,
) -> TraceContext | None:
    """在当前 Trace 上下文内补充 turn/room/profile 信息（不新建 trace_id）。"""
    current = _TRACE_CTX.get()
    if current is None:
        return None
    updated = replace(
        current,
        room_id=int(room_id) if room_id is not None else current.room_id,
        turn_id=str(turn_id) if turn_id is not None else current.turn_id,
        profile_id=int(profile_id) if profile_id is not None else current.profile_id,
        request_id=str(request_id) if request_id is not None else current.request_id,
        source=str(source) if source is not None else current.source,
    )
    _TRACE_CTX.set(updated)
    return updated


def run_with_trace(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """在当前线程用当前 Context 副本执行（需在发起线程调用 ctx.run 语义）。"""
    return copy_context().run(func, *args, **kwargs)


def run_with_trace_snapshot(
    trace_context: "TraceContext | None",
    func: Callable[..., Any],
    /,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """线程池任务入口：显式传入父线程捕获的 TraceContext 快照。"""
    if trace_context is None:
        return func(*args, **kwargs)
    token = _TRACE_CTX.set(trace_context)
    try:
        return func(*args, **kwargs)
    finally:
        _TRACE_CTX.reset(token)
