"""持久化 Agent 任务 outbox 与进程内 worker。

暗线首聊/回复先落 agent_job，再由 worker 处理；重启后 pending 任务仍可继续。
"""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update

from app.application.mode_agent import ruleset_modes
from app.config import settings
from app.infrastructure.db.models import AgentJob, Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

MAX_ATTEMPTS = 3

# 任务类型 → 默认的 A2A 两端；具体调用可在 payload 里覆盖。
_A2A_DEFAULTS: dict[str, tuple[str, str]] = {
    "secret_open": ("story", "secret_agent"),
    "secret_reply": ("player", "secret_agent"),
}


def a2a_identity(
    *,
    room_id: int,
    job_id: int,
    kind: str,
    payload: dict[str, Any],
    attempt: int,
) -> dict[str, Any]:
    """为一次 AgentJob 生成稳定的 A2A 身份；不新增数据库列。"""
    default_from, default_to = _A2A_DEFAULTS.get(kind, ("system", kind))
    return {
        "trace_id": str(payload.get("trace_id") or f"room:{room_id}:job:{job_id}"),
        "request_id": str(payload.get("request_id") or f"job:{job_id}"),
        "from_agent": str(payload.get("from_agent") or default_from),
        "to_agent": str(payload.get("to_agent") or default_to),
        "task": str(payload.get("task") or kind),
        "attempt": int(attempt),
    }


def record_a2a_event(room_id: int, event_type: str, payload: dict[str, Any]) -> None:
    """A2A 观测事件；失败不能影响主任务。"""
    try:
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                return
            GameRepository().append_event(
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
    except Exception:
        # 观测失败不阻塞 Agent 任务。
        return


def enqueue(
    session,
    room_id: int,
    kind: str,
    payload: dict[str, Any],
    *,
    delay_seconds: int = 0,
) -> AgentJob:
    now = utcnow()
    job = AgentJob(
        room_id=room_id,
        kind=kind,
        payload_json=payload,
        status="pending",
        attempts=0,
        available_at=now + timedelta(seconds=delay_seconds),
        created_at=now,
        updated_at=now,
    )
    session.add(job)
    session.flush()
    return job


class AgentJobWorker:
    def __init__(
        self,
        interval: float | None = None,
        ruleset_mode: str | None = None,
    ) -> None:
        self.interval = interval or settings.agent_worker_interval
        # 指定模式后只处理该规则游戏的房间任务；空值处理全部。
        self.ruleset_mode = ruleset_mode or settings.agent_worker_mode or None
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="agent-job-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def run_forever(self) -> None:
        while not self._stop.wait(self.interval):
            self.run_once()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.run_once()

    def run_once(self) -> bool:
        job_id: int | None = None
        room_id: int | None = None
        identity: dict[str, Any] | None = None
        started = 0.0
        with db_session() as session:
            now = datetime.now(timezone.utc)
            # 回收超时的 processing 任务，避免 worker 崩溃后永久卡住。
            session.execute(
                update(AgentJob)
                .where(
                    AgentJob.status == "processing",
                    AgentJob.locked_at < now - timedelta(minutes=5),
                )
                .values(
                    status="pending",
                    locked_by=None,
                    locked_at=None,
                    updated_at=now,
                )
            )
            statement = (
                select(AgentJob)
                .select_from(AgentJob)
                .join(Room, Room.id == AgentJob.room_id)
                .where(
                    AgentJob.status == "pending",
                    AgentJob.available_at <= now,
                )
            )
            if self.ruleset_mode:
                ruleset_ids = ruleset_modes().get(self.ruleset_mode, [])
                if not ruleset_ids:
                    return False
                statement = statement.where(Room.ruleset_id.in_(ruleset_ids))
            job = session.scalar(statement.order_by(AgentJob.id).limit(1))
            if job is None:
                return False
            next_attempt = int(job.attempts or 0) + 1
            claimed = session.execute(
                update(AgentJob)
                .where(
                    AgentJob.id == job.id,
                    AgentJob.status == "pending",
                )
                .values(
                    status="processing",
                    attempts=next_attempt,
                    locked_by=self.worker_id,
                    locked_at=now,
                    updated_at=now,
                )
            )
            if claimed.rowcount == 0:
                # 另一个 worker 抢先拿到；本轮交给它。
                return True
            job_id = job.id
            room_id = job.room_id
            kind = job.kind
            payload = dict(job.payload_json or {})
            attempts = next_attempt
            identity = a2a_identity(
                room_id=room_id,
                job_id=job_id,
                kind=kind,
                payload=payload,
                attempt=attempts,
            )
            started = time.perf_counter()

        # 只读观测：请求开始 / 重试。失败不影响主任务。
        if room_id is not None and identity is not None:
            record_a2a_event(
                room_id,
                "a2a.requested",
                {**identity, "input": payload},
            )
            if attempts > 1:
                record_a2a_event(
                    room_id,
                    "a2a.retried",
                    {
                        **identity,
                        "retry_after_ms": 30 * (attempts - 1) * 1000,
                    },
                )

        try:
            self._dispatch(kind, payload)
        except Exception as exc:  # 任务失败进入重试/失败，不影响主流程
            retry_after_s = 30 * attempts if attempts < MAX_ATTEMPTS else None
            with db_session() as session:
                job = session.get(AgentJob, job_id)
                if job is not None:
                    job.last_error = str(exc)[:1000]
                    job.updated_at = utcnow()
                    job.locked_by = None
                    job.locked_at = None
                    if attempts >= MAX_ATTEMPTS:
                        job.status = "failed"
                    else:
                        job.status = "pending"
                        job.available_at = utcnow() + timedelta(
                            seconds=retry_after_s or 0
                        )
            if room_id is not None and identity is not None:
                record_a2a_event(
                    room_id,
                    "a2a.responded",
                    {
                        **identity,
                        "status": (
                            "failed" if attempts >= MAX_ATTEMPTS else "retryable"
                        ),
                        "error_code": exc.__class__.__name__,
                        "error_message": str(exc)[:1000],
                        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                        "retry_after_ms": (
                            retry_after_s * 1000 if retry_after_s else None
                        ),
                        "usage": {},
                    },
                )
                record_a2a_event(
                    room_id,
                    "a2a.feedback",
                    {
                        **identity,
                        "verdict": ("revise" if attempts < MAX_ATTEMPTS else "reject"),
                        "reason_code": (
                            "retryable_error" if attempts < MAX_ATTEMPTS else "failed"
                        ),
                        "reason_text": str(exc)[:1000],
                        "suggested_fix": "",
                        "source": "system",
                    },
                )
            return True
        with db_session() as session:
            job = session.get(AgentJob, job_id)
            if job is not None:
                job.status = "done"
                job.locked_by = None
                job.locked_at = None
                job.updated_at = utcnow()
        if room_id is not None and identity is not None:
            record_a2a_event(
                room_id,
                "a2a.responded",
                {
                    **identity,
                    "status": "ok",
                    "error_code": None,
                    "error_message": "",
                    "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                    "retry_after_ms": None,
                    "usage": {},
                },
            )
        return True

    def _dispatch(self, kind: str, payload: dict[str, Any]) -> None:
        # 延迟导入，避免 service 与 worker 互相 import。
        from app.application.secret_thread_service import SecretThreadService

        service = SecretThreadService()
        if kind == "secret_open":
            service.process_open(str(payload.get("thread_id") or ""))
            return
        if kind == "secret_reply":
            service.process_reply_by_id(
                str(payload.get("thread_id") or ""),
                str(payload.get("answer") or ""),
            )
            return
        raise ValueError(f"未知 Agent 任务：{kind}")
