"""持久化 Agent 任务 outbox 与进程内 worker（P0-2 统一异步任务边界）。

所有后台异步任务统一落 `agent_job`：
- 暗线首聊/回复、故事链路生成、标题 Agent、故事预取、行动选项预热、故事记忆摘要；
- 统一优先级（数值小优先）、最大重试、超时/租约回收、取消、幂等键与结果持久化；
- 重启/进程崩溃后 pending 与超时 processing 任务可恢复；
- 执行失败进入有界重试/失败死信状态，不静默吞掉。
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
from sqlalchemy.exc import IntegrityError

from app.application.mode_agent import ruleset_modes
from app.config import settings
from app.infrastructure.db.models import AgentJob, Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

MAX_ATTEMPTS = 3

# 任务类型默认策略（数据化；enqueue 可显式覆盖）。priority 数值越小越优先。
DEFAULT_JOB_POLICY: dict[str, int] = {
    "priority": 100,
    "max_attempts": MAX_ATTEMPTS,
    "timeout_seconds": 300,
}
TASK_JOB_POLICIES: dict[str, dict[str, int]] = {
    "story_chain_generate": {"priority": 20, "max_attempts": 2, "timeout_seconds": 600},
    "title_generate": {"priority": 40, "max_attempts": 2, "timeout_seconds": 90},
    "secret_open": {"priority": 50, "max_attempts": 3, "timeout_seconds": 300},
    "secret_reply": {"priority": 55, "max_attempts": 3, "timeout_seconds": 300},
    "story_memory_summary": {
        "priority": 60,
        "max_attempts": 2,
        "timeout_seconds": 90,
    },
    "story_prefetch": {"priority": 70, "max_attempts": 1, "timeout_seconds": 600},
    "action_option_generate": {
        "priority": 80,
        "max_attempts": 1,
        "timeout_seconds": 40,
    },
}

# 任务类型 → 默认的 A2A 两端；具体调用可在 payload 里覆盖。
_A2A_DEFAULTS: dict[str, tuple[str, str]] = {
    "secret_open": ("story", "secret_agent"),
    "secret_reply": ("player", "secret_agent"),
    "title_generate": ("story", "title_agent"),
    "story_prefetch": ("story", "story_agent"),
    "action_option_generate": ("story", "action_option_agent"),
    "story_memory_summary": ("story", "memory_agent"),
}


def job_policy(kind: str) -> dict[str, int]:
    policy = dict(DEFAULT_JOB_POLICY)
    policy.update(TASK_JOB_POLICIES.get(str(kind or ""), {}))
    return policy


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    parsed = _as_utc(value)
    return parsed.isoformat(timespec="seconds") if parsed is not None else None


def _job_dict(job: AgentJob) -> dict[str, Any]:
    return {
        "id": int(job.id),
        "room_id": int(job.room_id),
        "kind": str(job.kind or ""),
        "status": str(job.status or ""),
        "attempts": int(job.attempts or 0),
        "max_attempts": int(job.max_attempts or MAX_ATTEMPTS),
        "priority": int(job.priority or 100),
        "timeout_seconds": int(job.timeout_seconds or 300),
        "idempotency_key": str(job.idempotency_key or ""),
        "cancel_requested": bool(job.cancel_requested),
        "last_error": str(job.last_error or ""),
        "payload": dict(job.payload_json or {}),
        "result": dict(job.result_json) if isinstance(job.result_json, dict) else None,
        "locked_by": job.locked_by,
        "locked_at": _iso(job.locked_at),
        "available_at": _iso(job.available_at),
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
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
        "schema_version": "a2a.message.v2",
        "protocol_version": "agent_collaboration.v1",
        "trace_id": str(payload.get("trace_id") or f"room:{room_id}:job:{job_id}"),
        "request_id": str(payload.get("request_id") or f"job:{job_id}"),
        "from_agent": str(payload.get("from_agent") or default_from),
        "to_agent": str(payload.get("to_agent") or default_to),
        "task": str(payload.get("task") or kind),
        "hop_count": int(payload.get("hop_count") or 0),
        "read_only": bool(payload.get("read_only", True)),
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
    priority: int | None = None,
    max_attempts: int | None = None,
    timeout_seconds: int | None = None,
    idempotency_key: str | None = None,
) -> AgentJob:
    """入队持久任务；带 idempotency_key 时同一 (room, kind, key) 返回既有任务。"""
    from app.domain.trace import current_trace_id

    policy = job_policy(kind)
    payload = dict(payload or {})
    if not payload.get("trace_id"):
        trace_id = current_trace_id()
        if trace_id:
            payload["trace_id"] = trace_id
    key = str(idempotency_key or "").strip()[:128] or None
    if key:
        existing = session.scalar(
            select(AgentJob).where(
                AgentJob.room_id == int(room_id),
                AgentJob.kind == str(kind),
                AgentJob.idempotency_key == key,
            )
        )
        if existing is not None:
            return existing
    # MySQL DATETIME 默认按秒取整；统一截断到秒避免 available_at 被进位到未来。
    now = utcnow().replace(microsecond=0)
    job = AgentJob(
        room_id=int(room_id),
        kind=str(kind),
        payload_json=payload,
        status="pending",
        attempts=0,
        available_at=now + timedelta(seconds=int(delay_seconds or 0)),
        priority=int(priority if priority is not None else policy["priority"]),
        max_attempts=int(
            max_attempts if max_attempts is not None else policy["max_attempts"]
        ),
        timeout_seconds=int(
            timeout_seconds
            if timeout_seconds is not None
            else policy["timeout_seconds"]
        ),
        idempotency_key=key,
        cancel_requested=False,
        result_json=None,
        created_at=now,
        updated_at=now,
    )
    if key:
        try:
            with session.begin_nested():
                session.add(job)
                session.flush()
        except IntegrityError:
            # 并发入队同幂等键：返回已提交/已存在的任务。
            existing = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == int(room_id),
                    AgentJob.kind == str(kind),
                    AgentJob.idempotency_key == key,
                )
            )
            if existing is not None:
                return existing
            raise
    else:
        session.add(job)
        session.flush()
    return job


def find_job(
    session,
    room_id: int,
    kind: str,
    idempotency_key: str,
) -> AgentJob | None:
    return session.scalar(
        select(AgentJob).where(
            AgentJob.room_id == int(room_id),
            AgentJob.kind == str(kind),
            AgentJob.idempotency_key == str(idempotency_key)[:128],
        )
    )


def list_jobs(
    *,
    room_id: int | None = None,
    kind: str = "",
    status: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    with db_session() as session:
        query = select(AgentJob.id).order_by(AgentJob.id.desc())
        if room_id is not None:
            query = query.where(AgentJob.room_id == int(room_id))
        if kind:
            query = query.where(AgentJob.kind == str(kind)[:32])
        if status:
            query = query.where(AgentJob.status == str(status)[:16])
        ids = list(
            session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
        )
        rows = [
            job
            for job in (session.get(AgentJob, int(job_id)) for job_id in ids)
            if job is not None
        ]
        return [_job_dict(job) for job in rows]


def cancel_job(job_id: int) -> dict[str, Any] | None:
    """取消任务：pending 直接 cancelled；processing 置 cancel_requested 待完成回收。"""
    with db_session() as session:
        job = session.get(AgentJob, int(job_id))
        if job is None:
            return None
        now = utcnow()
        if job.status == "pending":
            job.status = "cancelled"
            job.locked_by = None
            job.locked_at = None
            job.updated_at = now
        elif job.status == "processing":
            job.cancel_requested = True
            job.updated_at = now
        return _job_dict(job)


def cancel_room_jobs(
    room_id: int, *, kind: str = "", include_processing: bool = True
) -> int:
    with db_session() as session:
        query = select(AgentJob).where(
            AgentJob.room_id == int(room_id),
            AgentJob.status.in_(["pending", "processing"]),
        )
        if kind:
            query = query.where(AgentJob.kind == str(kind)[:32])
        rows = list(session.scalars(query).all())
        changed = 0
        now = utcnow()
        for job in rows:
            if job.status == "pending":
                job.status = "cancelled"
                job.locked_by = None
                job.locked_at = None
                job.updated_at = now
                changed += 1
            elif include_processing and job.status == "processing":
                job.cancel_requested = True
                job.updated_at = now
                changed += 1
        return changed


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

    def _recover_stale(self, session, now: datetime) -> bool:
        """回收超时/进程崩溃遗留的 processing 任务（重试或标记失败/取消）。"""
        rows = list(
            session.scalars(
                select(AgentJob).where(AgentJob.status == "processing")
            ).all()
        )
        recovered = False
        for job in rows:
            timeout = max(
                1,
                int(
                    job.timeout_seconds
                    or job_policy(job.kind)["timeout_seconds"]
                ),
            )
            locked = (
                _as_utc(job.locked_at)
                or _as_utc(job.updated_at)
                or _as_utc(job.created_at)
            )
            if locked is not None and now - locked < timedelta(seconds=timeout):
                continue
            max_attempts = int(
                job.max_attempts or job_policy(job.kind)["max_attempts"]
            )
            job.locked_by = None
            job.locked_at = None
            job.updated_at = now
            if bool(job.cancel_requested):
                job.status = "cancelled"
                job.last_error = "任务已取消（租约回收）"
            elif int(job.attempts or 0) >= max_attempts:
                job.status = "failed"
                job.last_error = (
                    f"任务超时或租约过期（attempts={int(job.attempts or 0)}/"
                    f"{max_attempts}，timeout={timeout}s）"
                )
            else:
                job.status = "pending"
                job.available_at = now
                job.last_error = "租约过期，重新排队"
            recovered = True
        return recovered

    def run_once(self) -> bool:
        job_id: int | None = None
        room_id: int | None = None
        kind = ""
        payload: dict[str, Any] = {}
        attempts = 0
        max_attempts = MAX_ATTEMPTS
        recovered_any = False
        started = 0.0
        identity: dict[str, Any] | None = None
        with db_session() as session:
            now = utcnow().replace(microsecond=0)
            recovered_any = self._recover_stale(session, now)
            if recovered_any:
                session.flush()
            statement = (
                select(AgentJob.id)
                .select_from(AgentJob)
                .join(Room, Room.id == AgentJob.room_id)
                .where(
                    AgentJob.status == "pending",
                    AgentJob.available_at <= now,
                    AgentJob.cancel_requested.is_(False),
                )
            )
            if self.ruleset_mode:
                ruleset_ids = ruleset_modes().get(self.ruleset_mode, [])
                if not ruleset_ids:
                    return False
                statement = statement.where(Room.ruleset_id.in_(ruleset_ids))
            job_id = session.scalar(
                statement.order_by(AgentJob.priority.asc(), AgentJob.id.asc()).limit(1)
            )
            if job_id is None:
                return bool(recovered_any)
            job = session.get(AgentJob, int(job_id))
            if job is None:
                return bool(recovered_any)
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
            max_attempts = int(
                job.max_attempts or job_policy(kind)["max_attempts"]
            )
            identity = a2a_identity(
                room_id=room_id,
                job_id=job_id,
                kind=kind,
                payload=payload,
                attempt=attempts,
            )
            started = time.perf_counter()
        self._execute_claimed(
            job_id=job_id,
            room_id=room_id,
            kind=kind,
            payload=payload,
            attempts=attempts,
            max_attempts=max_attempts,
            identity=identity,
            started=started,
        )
        return True

    def run_job_by_id(self, job_id: int) -> dict[str, Any] | None:
        """受控同步路径：仅当任务仍 pending 时领取并执行，避免与 worker 重复执行。"""
        claim_data: dict[str, Any] | None = None
        with db_session() as session:
            now = utcnow().replace(microsecond=0)
            job = session.get(AgentJob, int(job_id))
            if job is None:
                return None
            if job.status == "done" and isinstance(job.result_json, dict):
                return dict(job.result_json)
            if job.status != "pending" or bool(job.cancel_requested):
                return None
            next_attempt = int(job.attempts or 0) + 1
            claimed = session.execute(
                update(AgentJob)
                .where(AgentJob.id == job.id, AgentJob.status == "pending")
                .values(
                    status="processing",
                    attempts=next_attempt,
                    locked_by=self.worker_id,
                    locked_at=now,
                    updated_at=now,
                )
            )
            if claimed.rowcount == 0:
                return None
            payload = dict(job.payload_json or {})
            identity = a2a_identity(
                room_id=int(job.room_id),
                job_id=int(job.id),
                kind=str(job.kind),
                payload=payload,
                attempt=next_attempt,
            )
            claim_data = {
                "job_id": int(job.id),
                "room_id": int(job.room_id),
                "kind": str(job.kind),
                "payload": payload,
                "attempts": next_attempt,
                "max_attempts": int(
                    job.max_attempts or job_policy(job.kind)["max_attempts"]
                ),
                "identity": identity,
                "started": time.perf_counter(),
            }
        assert claim_data is not None
        result = self._execute_claimed(**claim_data)
        return result if isinstance(result, dict) else None

    def _execute_claimed(
        self,
        *,
        job_id: int,
        room_id: int,
        kind: str,
        payload: dict[str, Any],
        attempts: int,
        max_attempts: int,
        identity: dict[str, Any] | None,
        started: float,
    ) -> dict[str, Any] | None:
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
        from app.domain.trace import trace_scope

        trace_id = str((identity or {}).get("trace_id") or payload.get("trace_id") or "")
        try:
            with trace_scope(
                trace_id=trace_id or None,
                request_id=str((identity or {}).get("request_id") or ""),
                room_id=room_id,
                source=f"agent_job:{kind}",
            ):
                result = self._dispatch(
                    kind, {**payload, "_attempt": attempts}, room_id=room_id
                )
        except Exception as exc:  # 任务失败进入重试/失败，不影响主流程
            retry_after_s = 30 * attempts if attempts < max_attempts else None
            with db_session() as session:
                job = session.get(AgentJob, job_id)
                if job is not None:
                    job.last_error = str(exc)[:1000]
                    job.updated_at = utcnow()
                    job.locked_by = None
                    job.locked_at = None
                    if bool(job.cancel_requested):
                        job.status = "cancelled"
                    elif attempts >= max_attempts:
                        job.status = "failed"
                    else:
                        job.status = "pending"
                        job.available_at = utcnow().replace(
                            microsecond=0
                        ) + timedelta(seconds=retry_after_s or 0)
            if room_id is not None and identity is not None:
                record_a2a_event(
                    room_id,
                    "a2a.responded",
                    {
                        **identity,
                        "status": (
                            "failed" if attempts >= max_attempts else "retryable"
                        ),
                        "error_code": exc.__class__.__name__,
                        "error_message": str(exc)[:1000],
                        "latency_ms": round(
                            (time.perf_counter() - started) * 1000, 2
                        ),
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
                        "verdict": (
                            "revise" if attempts < max_attempts else "reject"
                        ),
                        "reason_code": (
                            "retryable_error"
                            if attempts < max_attempts
                            else "failed"
                        ),
                        "reason_text": str(exc)[:1000],
                        "suggested_fix": "",
                        "source": "system",
                    },
                )
            return None
        stored_result = (
            dict(result)
            if isinstance(result, dict)
            else ({"value": result} if isinstance(result, list) else {})
        )
        final_status = "done"
        with db_session() as session:
            job = session.get(AgentJob, job_id)
            if job is not None:
                job.result_json = stored_result
                job.updated_at = utcnow()
                job.locked_by = None
                job.locked_at = None
                if bool(job.cancel_requested) or job.status == "cancelled":
                    job.status = "cancelled"
                    final_status = "cancelled"
                else:
                    job.status = "done"
        if room_id is not None and identity is not None:
            record_a2a_event(
                room_id,
                "a2a.responded",
                {
                    **identity,
                    "status": (
                        "cancelled" if final_status == "cancelled" else "ok"
                    ),
                    "error_code": None,
                    "error_message": "",
                    "latency_ms": round(
                        (time.perf_counter() - started) * 1000, 2
                    ),
                    "retry_after_ms": None,
                    "usage": (
                        (stored_result.get("usage") or {})
                        if isinstance(stored_result, dict)
                        else {}
                    ),
                },
            )
        return stored_result

    def _dispatch(
        self, kind: str, payload: dict[str, Any], *, room_id: int | None = None
    ) -> Any:
        # 延迟导入，避免 service 与 worker 互相 import。
        from app.application.secret_thread_service import SecretThreadService

        service = SecretThreadService()
        if kind == "secret_open":
            service.process_open(str(payload.get("thread_id") or ""))
            return {}
        if kind == "secret_reply":
            service.process_reply_by_id(
                str(payload.get("thread_id") or ""),
                str(payload.get("answer") or ""),
            )
            return {}
        if kind == "story_chain_generate":
            from app.application.story_chain_job_service import (
                process_story_chain_job,
            )

            return process_story_chain_job(payload)
        if kind == "title_generate":
            from app.application.title_agent_service import TitleAgentService

            return TitleAgentService.process_job(
                int(payload.get("room_id") or room_id or 0)
            )
        if kind == "story_prefetch":
            from app.application.story_prefetch_service import (
                StoryPrefetchService,
            )

            return StoryPrefetchService.process_job(payload)
        if kind == "action_option_generate":
            from app.application.action_option_agent import ActionOptionAgent

            return ActionOptionAgent.process_job(payload)
        if kind == "story_memory_summary":
            from app.application.story_memory_service import StoryMemoryService

            return StoryMemoryService().enhance_stage_now(
                int(payload.get("room_id") or room_id or 0),
                str(payload.get("level") or ""),
                str(payload.get("stage_id") or ""),
                chain_id=str(payload.get("chain_id") or ""),
                branch_id=str(payload.get("branch_id") or ""),
            )
        raise ValueError(f"未知 Agent 任务：{kind}")
