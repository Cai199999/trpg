"""Agent Runtime 持久化执行服务（P1-1）。

职责：
- 把 `GameService.act` 的显式节点图（load_context → plan → tool_loop →
  validate → narrate → persist）落到 `agent_run` / `agent_run_checkpoint`；
- 每个节点转换带状态版本（`state_version`）做乐观并发控制；写入冲突抛
  `AGENT_RUN_CONFLICT`（409），绝不静默覆盖；
- 每步落 checkpoint，支持只读重放、失败节点重试、中断后恢复、取消与超时回收；
- 提供 `ActionRuntimeHandle` 给 GameService 使用；未启用时所有钩子为无副作用空操作。
"""

from __future__ import annotations

import copy
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.domain.agent_runtime import (
    AGENT_RUNTIME_SCHEMA_VERSION,
    LOAD_CONTEXT,
    PERSIST,
    RUNTIME_NODES,
    AgentRuntimeAborted,
    AgentRuntimeConcurrencyError,
    AgentRuntimeStateError,
    AgentRuntimeTransitionError,
    cancel_state,
    complete_node,
    fail_node_state,
    initial_state,
    interrupt_state,
    resume_state,
    retry_state,
    short_circuit_state,
    state_summary,
    validate_state,
)
from app.infrastructure.db.models import AgentRun, AgentRunCheckpoint, utcnow
from app.infrastructure.db.session import db_session


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    parsed = _as_utc(value)
    return parsed.isoformat(timespec="seconds") if parsed is not None else None


def _run_dict(run: AgentRun, *, include_state: bool = False) -> dict[str, Any]:
    state = dict(run.state_json or {})
    payload: dict[str, Any] = {
        "id": int(run.id),
        "room_id": int(run.room_id),
        "turn_id": str(run.turn_id or ""),
        "kind": str(run.kind or ""),
        "status": str(run.status or ""),
        "current_node": str(run.current_node or ""),
        "schema_version": str(run.schema_version or AGENT_RUNTIME_SCHEMA_VERSION),
        "state_version": int(run.state_version or 0),
        "checkpoint_seq": int(run.checkpoint_seq or 0),
        "attempt": int(run.attempt or 1),
        "cancel_requested": bool(run.cancel_requested),
        "timeout_seconds": int(run.timeout_seconds or 0),
        "lock_owner": run.lock_owner,
        "locked_at": _iso(run.locked_at),
        "started_at": _iso(run.started_at),
        "updated_at": _iso(run.updated_at),
        "finished_at": _iso(run.finished_at),
        "created_at": _iso(run.created_at),
        "input": copy.deepcopy(run.input_json or {}),
        "error": copy.deepcopy(run.error_json),
        "metrics": copy.deepcopy(run.metrics_json or {}),
        "summary": state_summary(state) if state else {},
    }
    if include_state:
        payload["state"] = copy.deepcopy(state)
    return payload


def _checkpoint_dict(row: AgentRunCheckpoint) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "run_id": int(row.run_id),
        "room_id": int(row.room_id),
        "turn_id": str(row.turn_id or ""),
        "seq": int(row.seq or 0),
        "node": str(row.node or ""),
        "event": str(row.event or ""),
        "attempt": int(row.attempt or 0),
        "state_version": int(row.state_version or 0),
        "artifact": copy.deepcopy(row.artifact_json or {}),
        "error": copy.deepcopy(row.error_json),
        "created_at": _iso(row.created_at),
    }


@contextmanager
def _session_scope(session: Session | None) -> Iterator[Session]:
    if session is not None:
        yield session
        return
    with db_session() as own_session:
        yield own_session


class AgentRuntimeService:
    """Agent Runtime 状态机持久化、checkpoint、重放、恢复服务。"""

    def __init__(self, repo: Any = None) -> None:
        self.repo = repo

    # ------------------------------------------------------------------
    # 运行创建与节点转换
    # ------------------------------------------------------------------
    def find_run_by_turn(
        self,
        session: Session,
        *,
        room_id: int,
        turn_id: str,
        kind: str = "action",
    ) -> AgentRun | None:
        return session.scalar(
            select(AgentRun).where(
                AgentRun.room_id == int(room_id),
                AgentRun.turn_id == str(turn_id)[:64],
                AgentRun.kind == str(kind)[:32],
            )
        )

    def create_run(
        self,
        session: Session,
        *,
        room_id: int,
        turn_id: str,
        kind: str = "action",
        input_payload: dict[str, Any] | None = None,
        timeout_seconds: int | None = None,
        lock_owner: str = "",
    ) -> AgentRun:
        existing = self.find_run_by_turn(
            session, room_id=room_id, turn_id=turn_id, kind=kind
        )
        if existing is not None:
            return existing
        timeout = int(
            timeout_seconds
            if timeout_seconds is not None
            else settings.agent_runtime_timeout_seconds
        )
        from app.domain.trace import current_trace_id

        payload = copy.deepcopy(dict(input_payload or {}))
        if not payload.get("trace_id"):
            trace_id = current_trace_id()
            if trace_id:
                payload["trace_id"] = trace_id
        state = initial_state(
            room_id=int(room_id),
            turn_id=str(turn_id),
            kind=str(kind),
            input_payload=payload,
            timeout_seconds=timeout,
        )
        now = utcnow().replace(microsecond=0)
        run = AgentRun(
            room_id=int(room_id),
            turn_id=str(turn_id)[:64],
            kind=str(kind)[:32],
            status="running",
            current_node=LOAD_CONTEXT,
            schema_version=AGENT_RUNTIME_SCHEMA_VERSION,
            state_version=1,
            checkpoint_seq=0,
            attempt=1,
            timeout_seconds=timeout,
            cancel_requested=False,
            lock_owner=str(lock_owner or "")[:128] or None,
            locked_at=now,
            input_json=copy.deepcopy(dict(payload or {})),
            state_json=state,
            error_json=None,
            metrics_json={},
            started_at=now,
            updated_at=now,
            created_at=now,
        )
        try:
            with session.begin_nested():
                session.add(run)
                session.flush()
        except IntegrityError:
            existing = self.find_run_by_turn(
                session, room_id=room_id, turn_id=turn_id, kind=kind
            )
            if existing is not None:
                return existing
            raise
        state["run_id"] = int(run.id)
        state["checkpoint_seq"] = 1
        run.state_json = state
        run.checkpoint_seq = 1
        session.flush()
        # checkpoint seq=1：run.created（load_context 已开始）。
        self._append_checkpoint(
            session,
            run,
            node=LOAD_CONTEXT,
            event="run.created",
            state=state,
            artifact=None,
            error=None,
            state_version=1,
            seq=1,
        )
        session.flush()
        return run

    def complete_node(
        self,
        run_id: int,
        node: str,
        *,
        artifact: dict[str, Any] | None = None,
        next_node: str | None = None,
        metrics: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any]:
        with _session_scope(session) as active:
            run = self._require_run(active, run_id)
            state = self._state_of(run)
            new_state = complete_node(
                state,
                node,
                artifact=artifact,
                next_node=next_node,
                metrics=metrics,
            )
            self._persist_transition(
                active,
                run,
                new_state,
                node=node,
                event="node.completed",
                artifact=artifact,
                error=None,
                expected_version=int(run.state_version or 1),
            )
            return new_state

    def fail_node(
        self,
        run_id: int,
        node: str,
        *,
        message: str = "",
        error_kind: str = "",
        code: str = "AGENT_RUN_FAILED",
        retryable: bool = True,
        details: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any]:
        with _session_scope(session) as active:
            run = self._require_run(active, run_id)
            state = self._state_of(run)
            new_state = fail_node_state(
                state,
                node,
                message=message,
                error_kind=error_kind,
                code=code,
                retryable=retryable,
                details=details,
            )
            self._persist_transition(
                active,
                run,
                new_state,
                node=node,
                event="node.failed",
                artifact=None,
                error=new_state.get("error"),
                expected_version=int(run.state_version or 1),
            )
            return new_state

    def short_circuit(
        self,
        run_id: int,
        node: str,
        *,
        reason: str,
        artifact: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any]:
        with _session_scope(session) as active:
            run = self._require_run(active, run_id)
            state = self._state_of(run)
            new_state = short_circuit_state(
                state,
                node,
                reason=reason,
                artifact=artifact,
            )
            self._persist_transition(
                active,
                run,
                new_state,
                node=node,
                event="run.short_circuited",
                artifact=artifact,
                error=None,
                expected_version=int(run.state_version or 1),
            )
            return new_state

    def guard(
        self,
        run_id: int,
        node: str,
        *,
        session: Session | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """节点执行前的取消/超时/节点一致性检查。

        - 外部 `request_cancel` 置位后：本节点标记 cancelled 并抛
          `AgentRuntimeAborted(kind="cancelled")`，调用方回滚未完成回合；
        - 超过 `timeout_seconds`：标记 failed(timeout) 并抛
          `AgentRuntimeAborted(kind="timeout")`。
        """
        aborted: AgentRuntimeAborted | None = None
        result_state: dict[str, Any] | None = None
        with _session_scope(session) as active:
            run = self._require_run(active, run_id)
            state = self._state_of(run)
            current_now = (now or utcnow()).replace(microsecond=0)
            if state["status"] != "running":
                if state["status"] == "cancelled":
                    aborted = AgentRuntimeAborted(
                        "cancelled",
                        "运行已取消",
                        node=node,
                        run_id=run_id,
                    )
                elif state["status"] == "failed" and (
                    (state.get("error") or {}).get("error_kind") == "timeout"
                ):
                    aborted = AgentRuntimeAborted(
                        "timeout",
                        "运行已超时",
                        node=node,
                        run_id=run_id,
                    )
                elif state["status"] == "completed":
                    result_state = state
                else:
                    raise AgentRuntimeTransitionError(
                        f"运行状态为 {state['status']}，不能进入节点 {node}",
                        current_node=str(state.get("current_node") or ""),
                        target_node=node,
                    )
            elif node != state["current_node"]:
                raise AgentRuntimeTransitionError(
                    f"运行当前节点为 {state['current_node']}，不能进入 {node}",
                    current_node=str(state["current_node"]),
                    target_node=node,
                )
            elif bool(run.cancel_requested):
                new_state = cancel_state(
                    state,
                    reason="运行被取消",
                    node=node,
                    now=_iso(current_now),
                )
                self._persist_transition(
                    active,
                    run,
                    new_state,
                    node=node,
                    event="run.cancelled",
                    artifact=None,
                    error=new_state.get("error"),
                    expected_version=int(run.state_version or 1),
                    extra={"cancel_requested": True},
                )
                aborted = AgentRuntimeAborted(
                    "cancelled",
                    "运行已取消",
                    node=node,
                    run_id=run_id,
                )
            else:
                started = (
                    _as_utc(run.started_at)
                    or _as_utc(run.created_at)
                    or current_now
                )
                timeout = max(
                    1,
                    int(
                        run.timeout_seconds
                        or settings.agent_runtime_timeout_seconds
                    ),
                )
                if current_now - started > timedelta(seconds=timeout):
                    new_state = fail_node_state(
                        state,
                        node,
                        message=f"运行超时（{timeout}s）",
                        error_kind="timeout",
                        code="AGENT_RUN_TIMEOUT",
                        retryable=True,
                        now=_iso(current_now),
                    )
                    self._persist_transition(
                        active,
                        run,
                        new_state,
                        node=node,
                        event="run.timed_out",
                        artifact=None,
                        error=new_state.get("error"),
                        expected_version=int(run.state_version or 1),
                    )
                    aborted = AgentRuntimeAborted(
                        "timeout",
                        f"运行超时（{timeout}s）",
                        node=node,
                        run_id=run_id,
                    )
                else:
                    result_state = state
        # 事务提交后再抛出，确保 cancelled/timeout 状态已持久化。
        if aborted is not None:
            raise aborted
        assert result_state is not None
        return result_state

    def request_cancel(
        self,
        run_id: int,
        *,
        reason: str = "",
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        """请求取消运行中的 run：协作式置位，guard/恢复路径负责落 cancelled。"""
        with _session_scope(session) as active:
            run = active.get(AgentRun, int(run_id))
            if run is None:
                return None
            if run.status == "running":
                run.cancel_requested = True
                run.updated_at = utcnow().replace(microsecond=0)
                active.flush()
            return _run_dict(run)

    def cancel_run(
        self,
        run_id: int,
        *,
        reason: str = "",
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        """立即把运行中的 run 转换到 cancelled 并落 checkpoint。"""
        with _session_scope(session) as active:
            run = active.get(AgentRun, int(run_id))
            if run is None:
                return None
            if run.status != "running":
                return _run_dict(run)
            state = self._state_of(run)
            new_state = cancel_state(state, reason=reason)
            self._persist_transition(
                active,
                run,
                new_state,
                node=str(new_state["current_node"]),
                event="run.cancelled",
                artifact=None,
                error=new_state.get("error"),
                expected_version=int(run.state_version or 1),
                extra={"cancel_requested": True},
            )
            return _run_dict(run)

    # ------------------------------------------------------------------
    # 中断回收 / 重试 / 恢复 / 重放
    # ------------------------------------------------------------------
    def recover_stale_runs(
        self,
        *,
        now: datetime | None = None,
        stale_seconds: int | None = None,
        room_id: int | None = None,
        session: Session | None = None,
    ) -> list[dict[str, Any]]:
        """回收超时/进程崩溃遗留的 running run；状态置 interrupted 可恢复/重试。"""
        current_now = (now or utcnow()).replace(microsecond=0)
        threshold = int(
            stale_seconds
            if stale_seconds is not None
            else settings.agent_runtime_stale_seconds
        )
        recovered: list[dict[str, Any]] = []
        with _session_scope(session) as active:
            query = select(AgentRun.id).where(AgentRun.status == "running")
            if room_id is not None:
                query = query.where(AgentRun.room_id == int(room_id))
            ids = list(active.scalars(query).all())
            for run_id in ids:
                run = active.get(AgentRun, int(run_id))
                if run is None or run.status != "running":
                    continue
                state = self._state_of(run)
                locked_at = (
                    _as_utc(run.locked_at)
                    or _as_utc(run.updated_at)
                    or _as_utc(run.created_at)
                    or current_now
                )
                if current_now - locked_at < timedelta(seconds=threshold):
                    continue
                timeout = max(
                    1,
                    int(
                        run.timeout_seconds
                        or settings.agent_runtime_timeout_seconds
                    ),
                )
                started = (
                    _as_utc(run.started_at)
                    or _as_utc(run.created_at)
                    or current_now
                )
                if bool(run.cancel_requested):
                    new_state = cancel_state(
                        state,
                        reason="运行已取消（超时回收）",
                        now=_iso(current_now),
                    )
                    event = "run.cancelled"
                    extra = {"cancel_requested": True}
                else:
                    timed_out = current_now - started > timedelta(seconds=timeout)
                    new_state = interrupt_state(
                        state,
                        reason=(
                            f"运行租约超时（timeout={timeout}s）"
                            if timed_out
                            else f"运行租约过期（stale={threshold}s）"
                        ),
                        error_kind="timeout" if timed_out else "stale",
                        code=(
                            "AGENT_RUN_TIMEOUT"
                            if timed_out
                            else "AGENT_RUN_STALE"
                        ),
                        now=_iso(current_now),
                    )
                    event = "run.interrupted"
                    extra = {}
                try:
                    self._persist_transition(
                        active,
                        run,
                        new_state,
                        node=str(new_state["current_node"]),
                        event=event,
                        artifact=None,
                        error=new_state.get("error"),
                        expected_version=int(run.state_version or 1),
                        extra=extra,
                    )
                except AgentRuntimeConcurrencyError:
                    # 另一进程已推进/完成该 run；跳过即可。
                    continue
                recovered.append(_run_dict(run))
        return recovered

    def retry_run(
        self,
        run_id: int,
        *,
        from_node: str | None = None,
        reason: str = "retry",
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        with _session_scope(session) as active:
            run = active.get(AgentRun, int(run_id))
            if run is None:
                return None
            state = self._state_of(run)
            new_state = retry_state(
                state, from_node=from_node, reason=reason
            )
            now = utcnow().replace(microsecond=0)
            run.cancel_requested = False
            run.lock_owner = None
            run.locked_at = now
            run.started_at = now
            self._persist_transition(
                active,
                run,
                new_state,
                node=str(new_state["current_node"]),
                event="run.retried",
                artifact=None,
                error=None,
                expected_version=int(run.state_version or 1),
                extra={"started_at": now, "locked_at": now},
            )
            return _run_dict(run, include_state=True)

    def resume_run(
        self,
        run_id: int,
        *,
        from_node: str | None = None,
        reason: str = "resume",
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        with _session_scope(session) as active:
            run = active.get(AgentRun, int(run_id))
            if run is None:
                return None
            state = self._state_of(run)
            new_state = resume_state(
                state, from_node=from_node, reason=reason
            )
            now = utcnow().replace(microsecond=0)
            run.cancel_requested = False
            run.lock_owner = None
            run.locked_at = now
            run.started_at = now
            self._persist_transition(
                active,
                run,
                new_state,
                node=str(new_state["current_node"]),
                event="run.resumed",
                artifact=None,
                error=None,
                expected_version=int(run.state_version or 1),
                extra={"started_at": now, "locked_at": now},
            )
            return _run_dict(run, include_state=True)

    def replay_run(self, run_id: int) -> dict[str, Any] | None:
        """只读重放：按 checkpoint 顺序还原状态机时间线并校验一致性。"""
        with db_session() as session:
            run = session.get(AgentRun, int(run_id))
            if run is None:
                return None
            rows = list(
                session.scalars(
                    select(AgentRunCheckpoint)
                    .where(AgentRunCheckpoint.run_id == int(run_id))
                    .order_by(AgentRunCheckpoint.seq.asc())
                ).all()
            )
            timeline = []
            replay_errors: list[str] = []
            previous_seq = 0
            previous_version = 0
            seen_nodes: list[str] = []
            for row in rows:
                if int(row.seq or 0) <= previous_seq:
                    replay_errors.append(f"checkpoint 序号非递增：{row.seq}")
                if int(row.state_version or 0) < previous_version:
                    replay_errors.append(
                        f"state_version 回退：{row.state_version}"
                    )
                previous_seq = int(row.seq or 0)
                previous_version = int(row.state_version or 0)
                if row.event in {"node.completed", "run.short_circuited"}:
                    if row.node not in seen_nodes:
                        seen_nodes.append(str(row.node))
                timeline.append(_checkpoint_dict(row))
            final_state = dict(run.state_json or {})
            if rows:
                last_version = int(rows[-1].state_version or 0)
                if last_version != int(run.state_version or 0):
                    replay_errors.append(
                        f"最后 checkpoint 版本 {last_version} 与 run 版本 "
                        f"{run.state_version} 不一致"
                    )
            replay_state = (
                copy.deepcopy(rows[-1].state_json)
                if rows and isinstance(rows[-1].state_json, dict)
                else final_state
            )
            return {
                "schema_version": "agent_run_replay.v1",
                "run": _run_dict(run),
                "checkpoints": timeline,
                "node_sequence": seen_nodes,
                "replayed_state": replay_state,
                "replay_ok": not replay_errors,
                "replay_errors": replay_errors,
            }

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_runs(
        self,
        *,
        room_id: int | None = None,
        status: str = "",
        kind: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            query = select(AgentRun.id).order_by(AgentRun.id.desc())
            if room_id is not None:
                query = query.where(AgentRun.room_id == int(room_id))
            if status:
                query = query.where(AgentRun.status == str(status)[:16])
            if kind:
                query = query.where(AgentRun.kind == str(kind)[:32])
            ids = list(
                session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
            )
            rows = [
                run
                for run in (session.get(AgentRun, int(run_id)) for run_id in ids)
                if run is not None
            ]
            return [_run_dict(run) for run in rows]

    def get_run_detail(
        self, run_id: int, *, include_checkpoints: bool = True
    ) -> dict[str, Any] | None:
        with db_session() as session:
            run = session.get(AgentRun, int(run_id))
            if run is None:
                return None
            payload = _run_dict(run, include_state=True)
            if include_checkpoints:
                rows = list(
                    session.scalars(
                        select(AgentRunCheckpoint)
                        .where(AgentRunCheckpoint.run_id == int(run_id))
                        .order_by(AgentRunCheckpoint.seq.asc())
                    ).all()
                )
                payload["checkpoints"] = [
                    _checkpoint_dict(row) for row in rows
                ]
            return payload

    # ------------------------------------------------------------------
    # 内部持久化
    # ------------------------------------------------------------------
    def _require_run(self, session: Session, run_id: int) -> AgentRun:
        run = session.get(AgentRun, int(run_id))
        if run is None:
            raise AgentRuntimeStateError(f"Agent 运行不存在：{run_id}")
        return run

    @staticmethod
    def _state_of(run: AgentRun) -> dict[str, Any]:
        state = copy.deepcopy(dict(run.state_json or {}))
        validate_state(state)
        return state

    def _persist_transition(
        self,
        session: Session,
        run: AgentRun,
        new_state: dict[str, Any],
        *,
        node: str,
        event: str,
        artifact: dict[str, Any] | None,
        error: dict[str, Any] | None,
        expected_version: int,
        extra: dict[str, Any] | None = None,
    ) -> None:
        now = utcnow().replace(microsecond=0)
        if not new_state.get("run_id"):
            new_state["run_id"] = int(run.id)
        next_seq = int(run.checkpoint_seq or 0) + 1
        new_state["checkpoint_seq"] = next_seq
        validate_state(new_state)
        values: dict[str, Any] = {
            "status": str(new_state["status"]),
            "current_node": str(new_state["current_node"]),
            "state_version": int(new_state["state_version"]),
            "checkpoint_seq": next_seq,
            "schema_version": str(new_state["schema_version"]),
            "input_json": copy.deepcopy(new_state.get("input") or {}),
            "state_json": copy.deepcopy(new_state),
            "error_json": copy.deepcopy(new_state.get("error")),
            "metrics_json": copy.deepcopy(new_state.get("metrics") or {}),
            "updated_at": now,
            "finished_at": (
                datetime.now(timezone.utc).replace(microsecond=0)
                if new_state["status"] != "running"
                else None
            ),
            "locked_at": (
                now if new_state["status"] == "running" else None
            ),
        }
        if extra:
            values.update(extra)
        result = session.execute(
            update(AgentRun)
            .where(
                AgentRun.id == int(run.id),
                AgentRun.state_version == int(expected_version),
            )
            .values(**values)
        )
        if int(result.rowcount or 0) != 1:
            current = session.get(AgentRun, int(run.id))
            raise AgentRuntimeConcurrencyError(
                int(run.id),
                expected=int(expected_version),
                current=int(current.state_version) if current else -1,
            )
        session.flush()
        session.expire(run)
        session.refresh(run)
        self._append_checkpoint(
            session,
            run,
            node=node,
            event=event,
            state=new_state,
            artifact=artifact,
            error=error,
            state_version=int(new_state["state_version"]),
        )
        session.flush()

    def _append_checkpoint(
        self,
        session: Session,
        run: AgentRun,
        *,
        node: str,
        event: str,
        state: dict[str, Any],
        artifact: dict[str, Any] | None,
        error: dict[str, Any] | None,
        state_version: int,
        seq: int | None = None,
    ) -> None:
        now = utcnow().replace(microsecond=0)
        # _persist_transition 已把 run.checkpoint_seq 更新到新序号；
        # 创建路径显式传入 seq=1。
        checkpoint_seq = int(seq if seq is not None else (run.checkpoint_seq or 1))
        attempt = int(
            ((state.get("node_states") or {}).get(node) or {}).get("attempt")
            or 1
        )
        checkpoint = AgentRunCheckpoint(
            run_id=int(run.id),
            room_id=int(run.room_id),
            turn_id=str(run.turn_id or ""),
            seq=checkpoint_seq,
            node=str(node or ""),
            event=str(event or ""),
            attempt=attempt,
            state_version=int(state_version),
            state_json=copy.deepcopy(state),
            artifact_json=copy.deepcopy(artifact or {}),
            error_json=copy.deepcopy(error),
            created_at=now,
        )
        session.add(checkpoint)
        session.flush()


class ActionRuntimeHandle:
    """GameService 每个行动回合持有的运行时句柄（未启用时所有操作为空操作）。"""

    def __init__(
        self,
        service: AgentRuntimeService,
        run_id: int | None,
        *,
        enabled: bool = True,
    ) -> None:
        self.service = service
        self.run_id = run_id
        self.enabled = bool(enabled and run_id is not None)
        self.state: dict[str, Any] | None = None

    @classmethod
    def disabled(cls, service: AgentRuntimeService) -> "ActionRuntimeHandle":
        return cls(service, None, enabled=False)

    def complete(
        self,
        node: str,
        *,
        artifact: dict[str, Any] | None = None,
        next_node: str | None = None,
        metrics: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        assert self.run_id is not None
        self.state = self.service.complete_node(
            self.run_id,
            node,
            artifact=artifact,
            next_node=next_node,
            metrics=metrics,
            session=session,
        )
        return self.state

    def short_circuit(
        self,
        node: str,
        *,
        reason: str,
        artifact: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        assert self.run_id is not None
        self.state = self.service.short_circuit(
            self.run_id,
            node,
            reason=reason,
            artifact=artifact,
            session=session,
        )
        return self.state

    def fail(
        self,
        node: str,
        *,
        message: str = "",
        error_kind: str = "",
        code: str = "AGENT_RUN_FAILED",
        retryable: bool = True,
        details: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        assert self.run_id is not None
        self.state = self.service.fail_node(
            self.run_id,
            node,
            message=message,
            error_kind=error_kind,
            code=code,
            retryable=retryable,
            details=details,
            session=session,
        )
        return self.state

    def guard(self, node: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        assert self.run_id is not None
        self.state = self.service.guard(self.run_id, node)
        return self.state

    def summary(self) -> dict[str, Any]:
        if not self.enabled or not isinstance(self.state, dict):
            return {"enabled": False}
        summary = state_summary(self.state)
        summary["enabled"] = True
        summary["run_id"] = self.run_id
        return summary


def begin_action_runtime(
    service: AgentRuntimeService,
    session: Session,
    *,
    room_id: int,
    turn_id: str,
    input_payload: dict[str, Any],
    lock_owner: str = "",
) -> ActionRuntimeHandle:
    """在房间事务内创建/复用持久 run，返回行动回合运行时句柄。"""
    if not bool(settings.agent_runtime_enabled):
        return ActionRuntimeHandle.disabled(service)
    run = service.create_run(
        session,
        room_id=room_id,
        turn_id=turn_id,
        kind="action",
        input_payload=input_payload,
        timeout_seconds=settings.agent_runtime_timeout_seconds,
        lock_owner=lock_owner,
    )
    handle = ActionRuntimeHandle(service, int(run.id), enabled=True)
    handle.state = copy.deepcopy(dict(run.state_json or {}))
    return handle
