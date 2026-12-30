"""P2 异步预生成：持久 AgentJob outbox 中分层生成正式故事，开局按签名复用。

- 任务写入 `agent_job`（kind=story_prefetch，幂等键 room+signature），由 AgentJobWorker 执行；
- 结果持久化在 job.result_json，跨进程/重启用签名读取；不匹配时开局走正常同步生成；
- 预生成失败不静默伪造结果，开局会重新同步尝试并如实报错。
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any

from app.config import settings


def request_signature(payload: Any) -> str:
    raw = json.dumps(
        copy.deepcopy(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _map_job_status(status: str) -> str:
    return {
        "pending": "running",
        "processing": "running",
        "done": "done",
        "failed": "failed",
        "cancelled": "failed",
    }.get(str(status or ""), "none")


class StoryPrefetchService:
    @staticmethod
    def _key(room_id: int, signature: str) -> str:
        return f"story_prefetch:{int(room_id)}:{str(signature or '')}"[:128]

    @classmethod
    def process_job(cls, payload: dict[str, Any]) -> dict[str, Any]:
        """AgentJobWorker 执行入口：按签名参数重新执行分层故事生成。"""
        from app.application.story_generator_service import StoryGeneratorService

        generate_kwargs = copy.deepcopy(payload.get("generate_kwargs") or {})
        blueprint_version = int(payload.get("blueprint_version") or 1)
        story_data = StoryGeneratorService().generate_layered_story(
            instantiate=True,
            blueprint_version=blueprint_version,
            force_layered=True,
            **generate_kwargs,
        )
        return {
            "signature": str(payload.get("signature") or ""),
            "story_data": story_data,
        }

    @classmethod
    def schedule(
        cls,
        room_id: int,
        signature: str,
        factory: Any = None,
        *,
        generate_kwargs: dict[str, Any] | None = None,
        blueprint_version: int = 1,
    ) -> dict[str, Any]:
        from sqlalchemy import select

        from app.application.agent_job_service import enqueue
        from app.infrastructure.db.models import AgentJob, utcnow
        from app.infrastructure.db.session import db_session

        if generate_kwargs is None:
            # 持久任务不能序列化闭包；兼容旧调用要求显式提供可序列化参数。
            raise ValueError("StoryPrefetchService.schedule 需要 generate_kwargs")
        payload = {
            "room_id": int(room_id),
            "signature": str(signature or ""),
            "blueprint_version": int(blueprint_version or 1),
            "generate_kwargs": copy.deepcopy(generate_kwargs),
        }
        key = cls._key(room_id, signature)
        with db_session() as session:
            existing = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == int(room_id),
                    AgentJob.kind == "story_prefetch",
                    AgentJob.idempotency_key == key,
                )
            )
            if existing is not None:
                if str(existing.status or "") in {"pending", "processing", "done"}:
                    return {
                        "scheduled": False,
                        "status": _map_job_status(existing.status),
                        "signature": signature,
                        "job_id": int(existing.id),
                    }
                now = utcnow().replace(microsecond=0)
                existing.status = "pending"
                existing.attempts = 0
                existing.available_at = now
                existing.last_error = None
                existing.locked_by = None
                existing.locked_at = None
                existing.cancel_requested = False
                existing.payload_json = payload
                existing.updated_at = now
                job_id = int(existing.id)
            else:
                job = enqueue(
                    session,
                    int(room_id),
                    "story_prefetch",
                    payload,
                    idempotency_key=key,
                )
                job_id = int(job.id)
        return {
            "scheduled": True,
            "status": "running",
            "signature": signature,
            "job_id": job_id,
        }

    @classmethod
    def _job_snapshot(
        cls, room_id: int, signature: str | None = None
    ) -> dict[str, Any] | None:
        from sqlalchemy import select

        from app.infrastructure.db.models import AgentJob
        from app.infrastructure.db.session import db_session

        with db_session() as session:
            query = select(AgentJob.id).where(
                AgentJob.room_id == int(room_id),
                AgentJob.kind == "story_prefetch",
            )
            if signature is not None:
                query = query.where(
                    AgentJob.idempotency_key == cls._key(room_id, signature)
                )
            job_id = session.scalar(query.order_by(AgentJob.id.desc()).limit(1))
            if job_id is None:
                return None
            job = session.get(AgentJob, int(job_id))
            if job is None:
                return None
            result = job.result_json if isinstance(job.result_json, dict) else {}
            payload = (
                job.payload_json if isinstance(job.payload_json, dict) else {}
            )
            return {
                "job_id": int(job.id),
                "raw_status": str(job.status or ""),
                "status": _map_job_status(job.status),
                "signature": str(payload.get("signature") or ""),
                "error": str(job.last_error or ""),
                "story_data": result.get("story_data")
                if isinstance(result.get("story_data"), dict)
                else None,
                "updated_at": job.updated_at,
            }

    @classmethod
    def wait(
        cls,
        room_id: int,
        signature: str,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        snapshot = cls._job_snapshot(room_id, signature)
        if snapshot is None:
            return None
        effective_timeout = (
            float(timeout)
            if timeout is not None
            else float(
                getattr(settings, "story_prefetch_wait_timeout_seconds", 300.0)
                or 300.0
            )
        )
        deadline = time.perf_counter() + max(0.0, effective_timeout)
        while snapshot is not None and snapshot["status"] == "running":
            if time.perf_counter() >= deadline:
                break
            time.sleep(0.05)
            snapshot = cls._job_snapshot(room_id, signature)
        if snapshot is None:
            return None
        if snapshot["status"] != "done" or not isinstance(
            snapshot.get("story_data"), dict
        ):
            return None
        return copy.deepcopy(snapshot["story_data"])

    @classmethod
    def status(cls, room_id: int) -> dict[str, Any]:
        snapshot = cls._job_snapshot(int(room_id))
        if snapshot is None:
            return {"status": "none", "signature": ""}
        return {
            "status": snapshot["status"],
            "signature": snapshot["signature"],
            "elapsed_seconds": None,
            "error": snapshot["error"],
            "job_id": snapshot["job_id"],
        }

    @classmethod
    def clear(cls, room_id: int | None = None) -> None:
        try:
            from app.application.agent_job_service import cancel_room_jobs

            if room_id is not None:
                cancel_room_jobs(int(room_id), kind="story_prefetch")
        except Exception:  # noqa: BLE001 - 清理失败不影响测试/调用
            pass
