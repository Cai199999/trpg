"""持久化 Agent 任务 outbox 与进程内 worker。

暗线首聊/回复先落 agent_job，再由 worker 处理；重启后 pending 任务仍可继续。
"""

from __future__ import annotations

import os
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update

from app.application.mode_agent import ruleset_modes
from app.config import settings
from app.infrastructure.db.models import AgentJob, Room, utcnow
from app.infrastructure.db.session import db_session

MAX_ATTEMPTS = 3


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
            kind = job.kind
            payload = dict(job.payload_json or {})
            attempts = next_attempt

        try:
            self._dispatch(kind, payload)
        except Exception as exc:  # 任务失败进入重试/失败，不影响主流程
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
                        job.available_at = utcnow() + timedelta(seconds=30 * attempts)
            return True
        with db_session() as session:
            job = session.get(AgentJob, job_id)
            if job is not None:
                job.status = "done"
                job.locked_by = None
                job.locked_at = None
                job.updated_at = utcnow()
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
