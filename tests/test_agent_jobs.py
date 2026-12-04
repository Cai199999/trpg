from datetime import timedelta

from sqlalchemy import select

from app.application.agent_job_service import AgentJobWorker, enqueue
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import AgentJob, Room
from app.infrastructure.db.session import db_session


def _room_id() -> int:
    with db_session() as session:
        room = session.scalar(select(Room).order_by(Room.id))
        if room is not None:
            return room.id
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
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


def test_two_workers_claim_different_jobs() -> None:
    room_id = _room_id()
    with db_session() as session:
        enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "missing-a", "answer": "a"},
        )
        enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "missing-b", "answer": "b"},
        )

    first = AgentJobWorker()
    second = AgentJobWorker()
    assert first.run_once() is True
    assert second.run_once() is True

    with db_session() as session:
        jobs = list(session.scalars(select(AgentJob)).all())
        assert jobs
        assert all(job.status == "done" for job in jobs)
        assert all(job.locked_by is None for job in jobs)


def test_stale_processing_job_is_recovered() -> None:
    room_id = _room_id()
    with db_session() as session:
        job = enqueue(
            session,
            room_id,
            "secret_reply",
            {"thread_id": "missing-stale", "answer": "x"},
        )
        job.status = "processing"
        job.locked_by = "dead-worker"
        job.locked_at = job.created_at - timedelta(minutes=10)
        job_id = job.id

    assert AgentJobWorker().run_once() is True
    with db_session() as session:
        job = session.get(AgentJob, job_id)
        assert job is not None
        assert job.status == "done"
        assert job.locked_by is None
