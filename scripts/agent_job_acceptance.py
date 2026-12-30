#!/usr/bin/env python3
"""P0-2 持久 Agent 任务边界真实模型验收（deepseek-flash）。

覆盖：
- 标题 Agent 持久任务（模拟进程崩溃遗留 processing 租约 -> 新 worker 恢复完成）；
- 故事预取持久任务（新 worker 真实分层生成 -> 开局按签名复用，不重复生成）；
- 行动选项持久任务/受控同步路径（真实模型结果入 job.result_json 与缓存）；
- 幂等（重复调度不产生重复任务/重复房间标题事件）与用量账本记录。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "true")
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("STORY_MEMORY_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = ROOT / "data" / "golden" / "eval" / "agent_job_acceptance_20261230.json"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _inline_character() -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    return {"source": "inline", "sheet": sheet}


def _process_until_done(job_id: int, *, timeout: float = 240.0) -> dict[str, Any]:
    from sqlalchemy import select

    from app.application.agent_job_service import AgentJobWorker
    from app.infrastructure.db.models import AgentJob
    from app.infrastructure.db.session import db_session

    deadline = time.time() + timeout
    worker = AgentJobWorker()
    while time.time() < deadline:
        with db_session() as session:
            job = session.get(AgentJob, int(job_id))
            if job is not None and str(job.status) in {"done", "failed", "cancelled"}:
                return {
                    "id": int(job.id),
                    "status": str(job.status),
                    "attempts": int(job.attempts or 0),
                    "last_error": str(job.last_error or ""),
                    "result_keys": sorted((job.result_json or {}).keys())
                    if isinstance(job.result_json, dict)
                    else [],
                }
        if not worker.run_once():
            time.sleep(0.2)
    with db_session() as session:
        job = session.get(AgentJob, int(job_id))
        return {
            "id": int(job_id),
            "status": str(job.status) if job is not None else "missing",
            "timeout": True,
        }


def main() -> int:
    from sqlalchemy import select

    from app.application.action_option_agent import ActionOptionAgent
    from app.application.agent_job_service import (
        AgentJobWorker,
        enqueue,
        list_jobs,
    )
    from app.application.game_service import GameService
    from app.application.llm_usage_service import list_llm_usage_records
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_prefetch_service import StoryPrefetchService
    from app.application.title_agent_service import (
        TITLE_PLACEHOLDER,
        TitleAgentService,
    )
    from app.config import settings
    from app.infrastructure.db.models import AgentJob, Event, Room, utcnow
    from app.infrastructure.db.session import db_session
    from datetime import timedelta

    report: dict[str, Any] = {
        "schema_version": "agent_job_acceptance.v1",
        "work_item": "P0-2 异步任务统一到持久任务边界",
        "output": str(OUTPUT),
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report.update(
            {
                "passed": False,
                "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
            }
        )
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update({"model": model, "provider": settings.llm_provider})
    try:
        reset_mysql_schema()
        settings.title_agent_llm_enabled = True
        settings.story_prefetch_enabled = True
        settings.story_pipeline_llm_enabled = True
        settings.story_pipeline_llm_min_duration_min = 45
        settings.story_pipeline_llm_short_story_override = False
        settings.story_pipeline_cache_enabled = False
        settings.action_option_agent_enabled = True
        settings.action_option_prefetch_enabled = True
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "custom"
        )
        service = GameService()

        # ---------------- 1) 标题 Agent：持久任务 + 崩溃租约恢复 ----------------
        TitleAgentService.clear()
        title_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                tags=["ocean", "investigation", "dark"],
                time_target_min=30,
                adventure="雨夜旧码头失踪案，调查者要在潮水封港前查清真相。",
                character=_inline_character(),
            )
        )
        with db_session() as session:
            room = session.get(Room, title_room)
            title_placeholder_ok = room.title == TITLE_PLACEHOLDER
            title_job = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == title_room,
                    AgentJob.kind == "title_generate",
                )
            )
            assert title_job is not None
            title_job_id = int(title_job.id)
            title_job_idem = str(title_job.idempotency_key or "")
            # 模拟上一进程在调用模型时崩溃：processing + 租约过期。
            title_job.status = "processing"
            title_job.attempts = 1
            title_job.locked_by = "crashed-worker"
            title_job.locked_at = utcnow() - timedelta(seconds=300)
        duplicate_title = TitleAgentService.schedule(title_room)
        title_job_result = _process_until_done(title_job_id, timeout=120)
        with db_session() as session:
            room = session.get(Room, title_room)
            title_after = str(room.title or "")
            title_state = dict(room.state_json or {})
            title_events = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == title_room,
                        Event.type == "room.title.generated",
                    )
                ).all()
            )
        title_ok = (
            title_placeholder_ok
            and title_job_result.get("status") == "done"
            and title_job_result.get("attempts") == 2
            and title_after != TITLE_PLACEHOLDER
            and title_after == str(title_state.get("title") or title_after)
            and title_state.get("title_status") == "generated"
            and len(title_events) == 1
            and duplicate_title.get("scheduled") is False
        )

        # ---------------- 2) 故事预取：持久任务 + 开局复用 ----------------
        prefetch_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                title="预取验收故事",
                tags=["ocean", "investigation", "dark"],
                time_target_min=60,
                adventure="雾港灯塔守夜人失踪，调查者需要在潮水涨满前查明真相。",
                character=_inline_character(),
            )
        )
        RoomService().set_ready(prefetch_room, profile["id"], True)
        prefetch_again = service.maybe_prefetch_generated_story(prefetch_room)
        with db_session() as session:
            prefetch_job = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == prefetch_room,
                    AgentJob.kind == "story_prefetch",
                )
            )
            assert prefetch_job is not None
            prefetch_job_id = int(prefetch_job.id)
            prefetch_pending_initial = str(prefetch_job.status) == "pending"
        prefetch_job_result = _process_until_done(prefetch_job_id, timeout=300)
        prefetch_status_done = StoryPrefetchService.status(prefetch_room)
        service.start(prefetch_room, profile_id=profile["id"])
        prefetch_events = service.get_events(prefetch_room)
        finalized = [e for e in prefetch_events if e["type"] == "story.finalized"]
        with db_session() as session:
            prefetch_room_row = session.get(Room, prefetch_room)
            prefetch_state = dict(prefetch_room_row.state_json or {})
            prefetch_jobs_count = len(
                list(
                    session.scalars(
                        select(AgentJob).where(
                            AgentJob.room_id == prefetch_room,
                            AgentJob.kind == "story_prefetch",
                        )
                    ).all()
                )
            )
        prefetch_ok = (
            prefetch_pending_initial
            and prefetch_again.get("scheduled") is False
            and prefetch_job_result.get("status") == "done"
            and "story_data" in (prefetch_job_result.get("result_keys") or [])
            and prefetch_status_done.get("status") == "done"
            and prefetch_jobs_count == 1
            and bool(finalized)
            and finalized[-1]["payload"].get("prefetch_hit") is True
            and prefetch_state.get("story_stage") == "final"
        )

        # ---------------- 3) 行动选项：持久任务/受控同步路径 ----------------
        action_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                title="行动选项验收故事",
                tags=["ocean", "investigation", "dark"],
                time_target_min=30,
                adventure="潮汐记录被篡改，调查者需要核对灯塔日志与码头传闻。",
                character=_inline_character(),
            )
        )
        service.start(action_room, profile_id=profile["id"])
        service.act(
            action_room,
            "我检查灯塔控制室里的潮汐记录与无线电设备。",
            profile_id=profile["id"],
        )
        # 处理 act 中预热的 action_option 任务（若受控同步路径尚未执行）。
        for _ in range(8):
            jobs = list_jobs(room_id=action_room, kind="action_option_generate", limit=50)
            pending = [j for j in jobs if j["status"] in {"pending", "processing"}]
            if not pending:
                break
            AgentJobWorker().run_once()
            time.sleep(0.2)
        action_jobs = list_jobs(room_id=action_room, kind="action_option_generate", limit=50)
        done_action_jobs = [j for j in action_jobs if j["status"] == "done"]
        action_options_in_state = {}
        with db_session() as session:
            row = session.get(Room, action_room)
            action_options_in_state = dict(
                (row.state_json or {}).get("action_options") or {}
            )
        action_ok = bool(done_action_jobs) and all(
            isinstance(job.get("result"), dict) and job["result"].get("options")
            for job in done_action_jobs
        ) and bool(action_options_in_state.get("options"))

        # ---------------- 用量账本与幂等/无重复 ----------------
        usage_records = list_llm_usage_records(limit=500)
        usage_by_purpose: dict[str, int] = {}
        usage_tokens = 0
        for record in usage_records:
            purpose = str(record.get("purpose") or "unknown")
            usage_by_purpose[purpose] = usage_by_purpose.get(purpose, 0) + 1
            usage_tokens += int(record.get("total_tokens") or 0)
        all_jobs = list_jobs(limit=200)
        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            "title_job_crash_recovered_and_done": title_ok,
            "story_prefetch_job_done_and_reused": prefetch_ok,
            "action_option_job_done": action_ok,
            "idempotent_no_duplicate_tasks": prefetch_jobs_count == 1
            and duplicate_title.get("scheduled") is False,
            "llm_usage_recorded": bool(usage_records)
            and usage_tokens > 0
            and usage_by_purpose.get("title_agent", 0) >= 1
            and usage_by_purpose.get("action_option", 0) >= 1,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "title": {
                    "room_id": title_room,
                    "job": {
                        "id": title_job_id,
                        "idempotency_key": title_job_idem,
                        **title_job_result,
                    },
                    "title": title_after,
                    "title_status": title_state.get("title_status"),
                    "generated_event_count": len(title_events),
                    "duplicate_schedule": duplicate_title,
                },
                "story_prefetch": {
                    "room_id": prefetch_room,
                    "job": {"id": prefetch_job_id, **prefetch_job_result},
                    "duplicate_schedule": prefetch_again,
                    "status": prefetch_status_done,
                    "prefetch_hit": bool(finalized)
                    and finalized[-1]["payload"].get("prefetch_hit") is True,
                    "story_stage": prefetch_state.get("story_stage"),
                    "job_count": prefetch_jobs_count,
                },
                "action_option": {
                    "room_id": action_room,
                    "jobs": [
                        {
                            "id": job["id"],
                            "status": job["status"],
                            "attempts": job["attempts"],
                            "has_options": bool(
                                isinstance(job.get("result"), dict)
                                and job["result"].get("options")
                            ),
                            "result_source": (
                                (job.get("result") or {}).get("source")
                                if isinstance(job.get("result"), dict)
                                else None
                            ),
                        }
                        for job in action_jobs
                    ],
                    "state_has_options": bool(action_options_in_state.get("options")),
                },
                "usage": {
                    "records": len(usage_records),
                    "total_tokens": usage_tokens,
                    "by_purpose": dict(sorted(usage_by_purpose.items())),
                },
                "jobs_total": len(all_jobs),
            }
        )
    except Exception as exc:  # noqa: BLE001
        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            }
        )
    _write(report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "error": report.get("error"),
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
