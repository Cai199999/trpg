"""P0-2 持久 Agent 任务边界：优先级/重试/超时租约/取消/幂等/多 Worker/任务收口。"""

from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.application.agent_job_service import (
    AgentJobWorker,
    cancel_job,
    enqueue,
    list_jobs,
)
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import AgentJob, Event, Room, utcnow
from app.infrastructure.db.session import db_session


def _room_id() -> int:
    with db_session() as session:
        room = session.scalar(select(Room).order_by(Room.id))
        if room is not None:
            return room.id
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )


def test_enqueue_idempotency_priority_and_pending_cancel(monkeypatch) -> None:
    room_id = _room_id()
    with db_session() as session:
        first = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "idem", "answer": "a"},
            idempotency_key="idem-key-1",
        )
        duplicate = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "idem", "answer": "a"},
            idempotency_key="idem-key-1",
        )
        assert duplicate.id == first.id
        low = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "low", "answer": "b"},
            priority=100,
        )
        high = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "high", "answer": "c"},
            priority=10,
        )
        assert first.priority == 55  # secret_reply 默认策略
        assert low.priority == 100 and high.priority == 10
        first_id = first.id
        high_id = high.id
        low_id = low.id

    # 幂等任务取消后不再执行。
    cancelled = cancel_job(first_id)
    assert cancelled is not None
    assert cancelled["status"] == "cancelled"

    worker = AgentJobWorker()
    order: list[int] = []

    def fake_dispatch(kind, payload, *, room_id=None):
        order.append(int(payload.get("marker") or 0))
        return {"ok": True, "marker": payload.get("marker")}

    with db_session() as session:
        job = session.get(AgentJob, high_id)
        job.payload_json = {"marker": 1}
        job2 = session.get(AgentJob, low_id)
        job2.payload_json = {"marker": 2}
    monkeypatch.setattr(worker, "_dispatch", fake_dispatch)
    assert worker.run_once() is True
    assert worker.run_once() is True
    # 高优先级（数值小）先于后入队的低优先级。
    assert order == [1, 2]
    with db_session() as session:
        assert session.get(AgentJob, first_id).status == "cancelled"
        for job_id in (high_id, low_id):
            stored = session.get(AgentJob, job_id)
            assert stored is not None
            assert stored.status == "done"
            assert isinstance(stored.result_json, dict)
            assert stored.locked_by is None
    jobs = list_jobs(room_id=room_id, kind="secret_reply", limit=10)
    assert len(jobs) >= 3 and jobs[0]["status"] in {"done", "cancelled"}


def test_retry_max_timeout_lease_recovery_and_processing_cancel(monkeypatch) -> None:
    room_id = _room_id()
    with db_session() as session:
        failing = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "fail", "answer": "x"},
            max_attempts=2,
            timeout_seconds=60,
        )
        stale = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "stale", "answer": "y"},
            max_attempts=2,
            timeout_seconds=60,
        )
        exhausted = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "exhausted", "answer": "z"},
            max_attempts=1,
            timeout_seconds=60,
        )
        cancelling = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "cancel", "answer": "w"},
            delay_seconds=3600,
            max_attempts=3,
            timeout_seconds=60,
        )
        failing_id = failing.id
        stale_id = stale.id
        exhausted_id = exhausted.id
        cancelling_id = cancelling.id

    worker = AgentJobWorker()
    dispatched: list[str] = []

    def flaky_dispatch(kind, payload, *, room_id=None):
        thread_id = str(payload.get("thread_id") or "")
        dispatched.append(thread_id)
        if thread_id == "fail":
            raise RuntimeError("boom")
        return {"thread_id": thread_id}

    monkeypatch.setattr(worker, "_dispatch", flaky_dispatch)
    # 第一次失败：pending + attempts=1 + 重试延迟。
    assert worker.run_once() is True
    with db_session() as session:
        job = session.get(AgentJob, failing_id)
        assert job is not None
        assert job.status == "pending"
        assert job.attempts == 1
        assert "boom" in (job.last_error or "")
        job.available_at = utcnow() - timedelta(seconds=1)
    # 第二次失败达到 max_attempts=2 -> failed 死信。
    assert worker.run_once() is True
    with db_session() as session:
        job = session.get(AgentJob, failing_id)
        assert job is not None
        assert job.status == "failed"
        assert job.attempts == 2
        assert "boom" in (job.last_error or "")

    # 模拟进程崩溃：processing 且租约过期 -> 新 worker 恢复并重试成功。
    with db_session() as session:
        stale_job = session.get(AgentJob, stale_id)
        stale_job.status = "processing"
        stale_job.attempts = 1
        stale_job.locked_by = "dead-worker"
        stale_job.locked_at = utcnow() - timedelta(minutes=10)
    assert worker.run_once() is True
    with db_session() as session:
        stale_job = session.get(AgentJob, stale_id)
        assert stale_job is not None
        assert stale_job.status == "done"
        assert stale_job.locked_by is None
        assert "stale" in dispatched

    # 已达最大重试的 processing 超时任务标记 failed，不静默重跑。
    with db_session() as session:
        exhausted_job = session.get(AgentJob, exhausted_id)
        exhausted_job.status = "processing"
        exhausted_job.attempts = 1
        exhausted_job.locked_by = "dead-worker"
        exhausted_job.locked_at = utcnow() - timedelta(minutes=10)
    assert worker.run_once() is True
    with db_session() as session:
        exhausted_job = session.get(AgentJob, exhausted_id)
        assert exhausted_job is not None
        assert exhausted_job.status == "failed"
        assert "超时" in (exhausted_job.last_error or "") or "租约" in (
            exhausted_job.last_error or ""
        )
        assert "exhausted" not in dispatched

    # 取消 processing 任务：置 cancel_requested，回收时标记 cancelled，不重跑。
    with db_session() as session:
        job = session.get(AgentJob, cancelling_id)
        assert job is not None
        job.status = "processing"
        job.attempts = 1
        job.locked_by = "dead-worker"
        job.locked_at = utcnow() - timedelta(minutes=10)
    cancelled_snapshot = cancel_job(cancelling_id)
    assert cancelled_snapshot is not None
    assert cancelled_snapshot["cancel_requested"] is True
    worker.run_once()
    with db_session() as session:
        job = session.get(AgentJob, cancelling_id)
        assert job is not None
        assert job.status == "cancelled"
        assert "cancel" not in dispatched


def test_two_workers_contend_single_dispatch(monkeypatch) -> None:
    room_id = _room_id()
    with db_session() as session:
        job = enqueue(session, room_id, "secret_reply", {"thread_id": "contend"})
        job_id = job.id
    counter = {"count": 0}
    lock = threading.Lock()

    def slow_dispatch(kind, payload, *, room_id=None):
        with lock:
            counter["count"] += 1
        time.sleep(0.05)
        return {"ok": True}

    barrier = threading.Barrier(2)
    workers = [AgentJobWorker(), AgentJobWorker()]
    for worker in workers:
        monkeypatch.setattr(worker, "_dispatch", slow_dispatch)

    def run(worker: AgentJobWorker) -> None:
        barrier.wait(timeout=5)
        worker.run_once()

    threads = [
        threading.Thread(target=run, args=(worker,)) for worker in workers
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert counter["count"] == 1
    with db_session() as session:
        stored = session.get(AgentJob, job_id)
        assert stored is not None
        assert stored.status == "done"
        assert stored.attempts == 1


def test_title_task_crash_recovery_and_idempotent_side_effect(monkeypatch) -> None:
    from app.application.story_generator_service import StoryGeneratorService
    from app.application.title_agent_service import (
        TITLE_PLACEHOLDER,
        TitleAgentService,
    )
    from app.config import settings

    custom = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    monkeypatch.setattr(
        StoryGeneratorService,
        "_draft_with_llm",
        lambda self, **kwargs: {
            "title": "草稿标题",
            "premise": "雨夜港口失踪案",
            "opening": "雨落在旧码头，钟声从雾里传来。",
            "beats": ["抵达码头", "寻找守塔人", "揭开潮钟"],
        },
    )
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "title_agent_llm_enabled", True)
    calls = {"count": 0}

    def fake_title_call(outline):
        calls["count"] += 1
        return '{"title":"雾港钟声"}'

    monkeypatch.setattr(
        TitleAgentService, "_default_call", staticmethod(fake_title_call)
    )
    TitleAgentService.clear()
    from tests.test_room_character_and_title import _inline_reporters

    try:
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=custom["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                tags=["ocean", "investigation", "dark"],
                difficulty="standard",
                time_target_min=30,
                adventure="雨夜旧码头失踪案",
                character=_inline_reporters(),
            )
        )
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room.title == TITLE_PLACEHOLDER
            job = session.scalar(
                select(AgentJob).where(
                    AgentJob.room_id == room_id, AgentJob.kind == "title_generate"
                )
            )
            assert job is not None
            assert job.status == "pending"
            assert job.idempotency_key == f"title:{room_id}"
            job_id = job.id
        # 幂等重复调度不产生新任务。
        again = TitleAgentService.schedule(room_id)
        assert again["scheduled"] is False
        # 模拟 worker 崩溃前已领取并执行过一次（attempts=1，租约过期）。
        with db_session() as session:
            job = session.get(AgentJob, job_id)
            job.status = "processing"
            job.attempts = 1
            job.locked_by = "crashed-worker"
            job.locked_at = utcnow() - timedelta(minutes=10)
        # 新 worker 进程从持久任务恢复并完成标题写入。
        assert AgentJobWorker().run_once() is True
        done = TitleAgentService.wait(room_id, timeout=5)
        assert done is not None and done["status"] == "done"
        assert done["title"] == "雾港钟声"
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room.title == "雾港钟声"
            job = session.get(AgentJob, job_id)
            assert job.status == "done"
            assert job.result_json["title"] == "雾港钟声"
            generated_events = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == room_id,
                        Event.type == "room.title.generated",
                    )
                ).all()
            )
            assert len(generated_events) == 1
        # 重复执行（如崩溃恢复重放）幂等：标题状态已生成，不再写事件。
        TitleAgentService.process_job(room_id)
        with db_session() as session:
            generated_events = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == room_id,
                        Event.type == "room.title.generated",
                    )
                ).all()
            )
            assert len(generated_events) == 1
        assert calls["count"] == 1
    finally:
        TitleAgentService.clear()


def test_action_option_and_memory_summary_via_persistent_worker(monkeypatch) -> None:
    from app.application.action_option_agent import ActionOptionAgent
    from app.application.story_memory_service import (
        StoryMemoryEnhancer,
        StoryMemoryService,
    )
    from app.config import settings

    room_id = _room_id()
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "action_option_agent_enabled", True)
    monkeypatch.setattr(settings, "action_option_prefetch_enabled", True)
    calls = {"count": 0}

    def fake_generate(self, narration, context=None):
        calls["count"] += 1
        return {
            "summary": "门厅里有湿脚印。",
            "options": ["我检查脚印。", "我问维尔太太。", "我上楼。"],
        }

    monkeypatch.setattr(ActionOptionAgent, "_generate_with_llm", fake_generate)
    agent = ActionOptionAgent()
    handle = agent.prefetch(
        "门厅里有湿脚印。",
        context={"current_node": {"title": "门厅"}},
        room_id=room_id,
    )
    assert handle is not None and handle["scheduled"] is True
    job_id = handle["job_id"]
    assert AgentJobWorker().run_once() is True
    result = agent.generate(
        narration="门厅里有湿脚印。",
        context={"current_node": {"title": "门厅"}},
        room_id=room_id,
    )
    assert result["options"] == ["我检查脚印。", "我问维尔太太。", "我上楼。"]
    assert calls["count"] == 1
    with db_session() as session:
        job = session.get(AgentJob, job_id)
        assert job is not None
        assert job.status == "done"
        assert job.result_json["summary"] == "门厅里有湿脚印。"

    # 故事记忆语义摘要任务：通过持久 Worker 执行并记录结果。
    monkeypatch.setattr(
        StoryMemoryService,
        "enhance_stage_now",
        lambda self, room, level, stage_id, **kwargs: {
            "ok": True,
            "version": 2,
            "source": "llm",
            "stage_id": stage_id,
        },
    )
    scheduled = StoryMemoryEnhancer.schedule(
        room_id, "small", "small:kn_01", base_version=1
    )
    assert scheduled["scheduled"] is True
    assert AgentJobWorker().run_once() is True
    waited = StoryMemoryEnhancer.wait(
        room_id, "small", "small:kn_01", base_version=1, timeout=2
    )
    assert waited is not None
    assert waited["status"] == "done"
    assert waited["result"]["ok"] is True
    assert waited["result"]["version"] == 2


def test_agent_jobs_api_list_and_cancel(client) -> None:
    room_id = _room_id()
    with db_session() as session:
        job = enqueue(
            session,
            room_id,
            "story_memory_summary",
            {"level": "small", "stage_id": "small:x"},
            idempotency_key="api-test-key",
        )
        job_id = job.id
    response = client.get(
        "/api/v1/quality-platform/agent-jobs",
        params={"room_id": room_id, "kind": "story_memory_summary", "limit": 10},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "agent_jobs.v1"
    assert any(item["id"] == job_id for item in body["items"])
    cancelled = client.post(
        f"/api/v1/quality-platform/agent-jobs/{job_id}/cancel"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["status"] == "cancelled"
    missing = client.post("/api/v1/quality-platform/agent-jobs/999999/cancel")
    assert missing.status_code == 404
