from app.application.a2a_metrics import A2AMetricsService
from app.application.agent_job_service import AgentJobWorker, enqueue
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import AgentJob
from app.infrastructure.db.session import db_session


def _custom_room() -> tuple[int, int]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, int(profile["id"])


def test_agent_job_emits_a2a_events_and_metrics() -> None:
    room_id, profile_id = _custom_room()
    with db_session() as session:
        job = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "missing-a2a", "answer": "我先观察"},
        )
        job_id = job.id

    worker = AgentJobWorker(ruleset_mode="custom")
    for _ in range(20):
        if not worker.run_once():
            break

    with db_session() as session:
        stored = session.get(AgentJob, job_id)
        assert stored is not None
        assert stored.status == "done"

    request_id = f"job:{job_id}"
    service = GameService()
    events = [
        event
        for event in service.get_events(room_id)
        if event["type"].startswith("a2a.")
    ]
    requested = [
        event
        for event in events
        if event["type"] == "a2a.requested"
        and event["payload"].get("request_id") == request_id
    ]
    responded = [
        event
        for event in events
        if event["type"] == "a2a.responded"
        and event["payload"].get("request_id") == request_id
    ]
    assert requested
    assert responded
    assert requested[-1]["payload"]["from_agent"] == "player"
    assert requested[-1]["payload"]["to_agent"] == "secret_agent"
    assert requested[-1]["payload"]["task"] == "secret_reply"
    assert responded[-1]["payload"]["status"] == "ok"
    assert responded[-1]["payload"]["latency_ms"] >= 0

    metrics = service.get_a2a_metrics(room_id, profile_id)
    assert metrics["requested"] >= 1
    assert metrics["responded"] >= 1
    assert metrics["success_rate"] == 1.0
    assert metrics["by_agent"]["player->secret_agent:secret_reply"]["ok"] >= 1

    trace = service.get_agent_trace(room_id, profile_id, event_type="a2a.requested")
    assert any(item["payload"].get("request_id") == request_id for item in trace)


def test_a2a_metrics_summarize_retry_and_failures() -> None:
    events = [
        {
            "type": "a2a.requested",
            "payload": {"request_id": "r1", "from_agent": "story", "to_agent": "item"},
        },
        {
            "type": "a2a.retried",
            "payload": {"request_id": "r1", "from_agent": "story", "to_agent": "item"},
        },
        {
            "type": "a2a.responded",
            "payload": {
                "request_id": "r1",
                "from_agent": "story",
                "to_agent": "item",
                "task": "story.item.create",
                "status": "retryable",
                "latency_ms": 120.0,
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        },
        {
            "type": "a2a.requested",
            "payload": {"request_id": "r2", "from_agent": "story", "to_agent": "item"},
        },
        {
            "type": "a2a.responded",
            "payload": {
                "request_id": "r2",
                "from_agent": "story",
                "to_agent": "item",
                "task": "story.item.create",
                "status": "ok",
                "latency_ms": 80.0,
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            },
        },
        {
            "type": "a2a.feedback",
            "payload": {
                "request_id": "r1",
                "from_agent": "story",
                "to_agent": "item",
                "task": "story.item.create",
                "verdict": "revise",
                "reason_code": "out_of_scene",
                "source": "system",
            },
        },
        {
            "type": "a2a.feedback",
            "payload": {
                "request_id": "r2",
                "from_agent": "story",
                "to_agent": "item",
                "task": "story.item.create",
                "verdict": "accept",
                "reason_code": "ok",
                "source": "human",
            },
        },
    ]
    summary = A2AMetricsService().summarize(events)
    assert summary["requested"] == 2
    assert summary["responded"] == 2
    assert summary["retried"] == 1
    assert summary["retry_rate"] == 0.5
    assert summary["success_rate"] == 0.5
    assert summary["tokens"] == 40
    assert summary["feedback"]["total"] == 2
    assert summary["feedback"]["accept"] == 1
    assert summary["feedback"]["revise"] == 1
    assert summary["feedback"]["acceptance_rate"] == 0.5
    group = summary["by_agent"]["story->item:story.item.create"]
    assert group["total"] == 2
    assert group["ok"] == 1
    assert group["retryable"] == 1
    assert group["p50_latency_ms"] > 0
    assert group["tokens"] == 40
    assert group["feedback_total"] == 2
    assert group["feedback_accept"] == 1
    assert group["feedback_revise"] == 1


def test_a2a_feedback_records_event_and_metrics() -> None:
    room_id, profile_id = _custom_room()
    service = GameService()
    result = service.record_a2a_feedback(
        room_id,
        profile_id,
        {
            "trace_id": "trace-1",
            "request_id": "request-1",
            "from_agent": "story",
            "to_agent": "item",
            "task": "story.item.create",
            "verdict": "revise",
            "reason_code": "out_of_scene",
            "reason_text": "道具与场景不符",
            "suggested_fix": "改成手电",
            "source": "human",
        },
    )
    assert result["recorded"] is True
    events = [
        event
        for event in service.get_events(room_id)
        if event["type"] == "a2a.feedback"
    ]
    assert events
    assert events[-1]["payload"]["request_id"] == "request-1"
    metrics = service.get_a2a_metrics(room_id, profile_id)
    assert metrics["feedback"]["total"] >= 1
    assert metrics["feedback"]["revise"] >= 1


def test_worker_failure_emits_system_feedback() -> None:
    room_id, _ = _custom_room()
    with db_session() as session:
        job = enqueue(session, room_id, "unknown_job", {"thread_id": "x"})
        job_id = job.id

    worker = AgentJobWorker(ruleset_mode="custom")
    for _ in range(20):
        with db_session() as session:
            stored = session.get(AgentJob, job_id)
            if stored is not None and int(stored.attempts or 0) > 0:
                break
        if not worker.run_once():
            break

    events = [
        event
        for event in GameService().get_events(room_id)
        if event["type"] == "a2a.feedback"
    ]
    feedback = [
        event
        for event in events
        if event["payload"].get("request_id") == f"job:{job_id}"
    ]
    assert feedback
    assert feedback[-1]["payload"]["source"] == "system"
    assert feedback[-1]["payload"]["verdict"] in {"revise", "reject"}

    # 清理失败任务，避免共享测试库里留下 pending job 影响其他用例。
    with db_session() as session:
        stored = session.get(AgentJob, job_id)
        if stored is not None:
            session.delete(stored)
