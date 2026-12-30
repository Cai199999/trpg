"""叙事质量中台任务队列：持久化 outbox + 进程内 worker。

- 任务先落 `narrative_quality_job`，重启后 pending 仍可继续；
- `evaluate`：批量评测；可选 `rewrite=True` 紧接自动改写并复评；
- `rewrite`：对已有评测执行自动改写并复评；
- 失败按 attempts 重试，达到上限显式 failed 并保留错误。
"""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import select, update

from app.application.narrative_platform import NarrativeQualityPlatformService
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import NarrativeQualityJob, utcnow
from app.infrastructure.db.session import db_session


def _iso(value: Any) -> str:
    return value.isoformat() if getattr(value, "isoformat", None) else str(value or "")


class NarrativeQualityJobService:
    def __init__(
        self,
        platform: NarrativeQualityPlatformService | None = None,
        *,
        max_attempts: int | None = None,
    ) -> None:
        self.platform = platform or NarrativeQualityPlatformService()
        self.max_attempts = max(
            1, int(max_attempts or settings.narrative_quality_job_max_attempts or 3)
        )

    def enqueue(
        self,
        kind: str = "evaluate",
        *,
        markdown: str | None = None,
        title: str = "",
        source: str = "uploaded_markdown",
        metadata: dict[str, Any] | None = None,
        use_llm: bool | None = None,
        rewrite: bool = False,
        evaluation_id: int | None = None,
    ) -> dict[str, Any]:
        normalized_kind = str(kind or "evaluate").strip().lower()
        if normalized_kind not in {"evaluate", "rewrite"}:
            raise GameError("NARRATIVE_JOB_KIND_INVALID", "不支持的任务类型", 422)
        payload: dict[str, Any] = {
            "title": str(title or ""),
            "source": str(source or "uploaded_markdown"),
            "metadata": dict(metadata or {}),
            "use_llm": use_llm,
            "rewrite": bool(rewrite),
        }
        if normalized_kind == "evaluate":
            if not str(markdown or "").strip():
                raise GameError(
                    "NARRATIVE_JOB_INPUT_INVALID", "评测任务需要 markdown 内容", 422
                )
            payload["markdown"] = str(markdown)
        else:
            if not evaluation_id or int(evaluation_id) <= 0:
                raise GameError(
                    "NARRATIVE_JOB_INPUT_INVALID", "改写任务需要 evaluation_id", 422
                )
            self.platform.get_evaluation(int(evaluation_id))
            payload["evaluation_id"] = int(evaluation_id)
        now = utcnow().replace(microsecond=0)
        with db_session() as session:
            job = NarrativeQualityJob(
                kind=normalized_kind,
                payload_json=payload,
                status="pending",
                attempts=0,
                result_json={},
                available_at=now,
                created_at=now,
                updated_at=now,
            )
            session.add(job)
            session.flush()
            return self._job_dict(job)

    def get(self, job_id: int) -> dict[str, Any]:
        with db_session() as session:
            job = session.get(NarrativeQualityJob, job_id)
            if job is None:
                raise GameError("NARRATIVE_JOB_NOT_FOUND", "任务不存在", 404)
            return self._job_dict(job)

    def list(self, *, status: str | None = None, limit: int = 50) -> dict[str, Any]:
        with db_session() as session:
            query = select(NarrativeQualityJob).order_by(NarrativeQualityJob.id.desc())
            if status:
                query = query.where(NarrativeQualityJob.status == status)
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 200)))).all()
            )
            return {
                "schema_version": "narrative_platform.v1",
                "items": [self._job_dict(row) for row in rows],
            }

    def run_once(self, worker_id: str | None = None) -> dict[str, Any] | None:
        """认领并执行一条 pending 任务；返回完成/失败后的任务视图。"""
        resolved_worker = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        job_id = None
        kind = ""
        payload: dict[str, Any] = {}
        attempts = 0
        with db_session() as session:
            now = datetime.now(timezone.utc)
            session.execute(
                update(NarrativeQualityJob)
                .where(
                    NarrativeQualityJob.status == "processing",
                    NarrativeQualityJob.locked_at < now - timedelta(minutes=10),
                )
                .values(
                    status="pending",
                    locked_by=None,
                    locked_at=None,
                    updated_at=now,
                )
            )
            row = session.scalar(
                select(NarrativeQualityJob)
                .where(
                    NarrativeQualityJob.status == "pending",
                    NarrativeQualityJob.available_at <= now,
                )
                .order_by(NarrativeQualityJob.id)
                .limit(1)
            )
            if row is None:
                return None
            attempts = int(row.attempts or 0) + 1
            claimed = session.execute(
                update(NarrativeQualityJob)
                .where(
                    NarrativeQualityJob.id == row.id,
                    NarrativeQualityJob.status == "pending",
                )
                .values(
                    status="processing",
                    attempts=attempts,
                    locked_by=resolved_worker,
                    locked_at=now,
                    updated_at=now,
                )
            )
            if claimed.rowcount == 0:
                return None
            job_id = row.id
            kind = row.kind
            payload = dict(row.payload_json or {})

        try:
            result = self._execute(kind, payload)
        except Exception as exc:  # noqa: BLE001 - 失败显式记录/重试
            with db_session() as session:
                row = session.get(NarrativeQualityJob, job_id)
                if row is None:
                    return None
                row.last_error = str(exc)[:1000]
                row.locked_by = None
                row.locked_at = None
                row.updated_at = utcnow()
                if attempts >= self.max_attempts:
                    row.status = "failed"
                else:
                    row.status = "pending"
                    row.available_at = utcnow() + timedelta(
                        seconds=float(settings.narrative_quality_job_retry_seconds or 30.0)
                        * attempts
                    )
                session.flush()
                return self._job_dict(row)
        with db_session() as session:
            row = session.get(NarrativeQualityJob, job_id)
            if row is None:
                return None
            row.status = "completed"
            row.result_json = result
            row.last_error = None
            row.locked_by = None
            row.locked_at = None
            row.updated_at = utcnow()
            session.flush()
            return self._job_dict(row)

    def _execute(self, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        use_llm = payload.get("use_llm")
        if kind == "evaluate":
            evaluated = self.platform.evaluate_markdown(
                str(payload.get("markdown") or ""),
                title=str(payload.get("title") or ""),
                source=str(payload.get("source") or "uploaded_markdown"),
                metadata=dict(payload.get("metadata") or {}),
                use_llm=use_llm,
            )
            result: dict[str, Any] = {
                "evaluation_id": evaluated["evaluation_id"],
                "artifact_id": evaluated["artifact_id"],
                "score": evaluated.get("score"),
                "passed": evaluated.get("passed"),
                "experiences_stored": evaluated.get("experiences_stored", 0),
            }
            if payload.get("rewrite"):
                revised = self.platform.rewrite_evaluation(
                    int(evaluated["evaluation_id"]),
                    use_llm=use_llm,
                    evaluation_use_llm=use_llm,
                )
                result["rewrite"] = {
                    "evaluation_id": revised["evaluation_id"],
                    "artifact_id": revised["artifact_id"],
                    "score": revised.get("score"),
                    "passed": revised.get("passed"),
                    "change_summary": (revised.get("rewrite") or {}).get(
                        "change_summary"
                    ),
                }
            return result
        revised = self.platform.rewrite_evaluation(
            int(payload.get("evaluation_id") or 0),
            use_llm=use_llm,
            evaluation_use_llm=use_llm,
        )
        return {
            "source_evaluation_id": int(payload.get("evaluation_id") or 0),
            "evaluation_id": revised["evaluation_id"],
            "artifact_id": revised["artifact_id"],
            "score": revised.get("score"),
            "passed": revised.get("passed"),
            "change_summary": (revised.get("rewrite") or {}).get("change_summary"),
        }

    @staticmethod
    def _job_dict(job: NarrativeQualityJob) -> dict[str, Any]:
        return {
            "schema_version": "narrative_platform.v1",
            "job_id": job.id,
            "kind": job.kind,
            "status": job.status,
            "attempts": job.attempts,
            "payload": dict(job.payload_json or {}),
            "result": dict(job.result_json or {}),
            "last_error": job.last_error or "",
            "locked_by": job.locked_by or "",
            "available_at": _iso(job.available_at),
            "created_at": _iso(job.created_at),
            "updated_at": _iso(job.updated_at),
        }


class NarrativeQualityJobWorker:
    def __init__(
        self,
        interval: float | None = None,
        service: NarrativeQualityJobService | None = None,
    ) -> None:
        self.interval = float(
            interval or settings.narrative_quality_worker_interval or 1.0
        )
        self.service = service or NarrativeQualityJobService()
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._on_job: Callable[[dict[str, Any]], None] | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="narrative-quality-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.run_once()
            except Exception:
                # 后台 worker 单轮异常不终止线程；任务错误已落 last_error。
                continue

    def run_once(self) -> dict[str, Any] | None:
        return self.service.run_once(worker_id=self.worker_id)
