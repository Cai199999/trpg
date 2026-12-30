"""后台空转写放大保护：AI autoplay closed 状态与闲置世界时钟不重复写整行。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import update

from app.application.ai_player_service import AIPlayerWorker
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.world_clock_service import WorldClockWorker
from app.infrastructure.db.models import Event, Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    return room_id, profile


def test_ai_worker_closed_speaker_state_does_not_rewrite_room() -> None:
    room_id, profile = _coc_room()
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "ada_morrow"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        narrative = session.scalar(
            select_event_narrative(room_id)
        )
        narrator_seq = int(narrative.seq) if narrative is not None else 0
        member = service.repo.list_members(session, room_id)[-1]
        state = dict(room.state_json or {})
        state["ai_autoplay"] = True
        state["ai_autoplay_last_at"] = 0
        state["ai_autoplay_spoken"] = {
            "seq": narrator_seq,
            "members": [int(member.id)],
            "closed": True,
        }
        service.repo.update_state(session, room, state)
        before_version = int(room.state_version or 0)

    worker = AIPlayerWorker(interval=0.001, tick=0.1)
    assert worker.run_once() is None

    with db_session() as session:
        room_after = session.get(Room, room_id)
        assert room_after is not None
        assert int(room_after.state_version or 0) == before_version
        state_after = dict(room_after.state_json or {})
        assert state_after["ai_autoplay_spoken"]["closed"] is True


def select_event_narrative(room_id: int):
    from sqlalchemy import select

    return (
        select(Event)
        .where(Event.room_id == room_id, Event.type == "narrative.completed")
        .order_by(Event.seq.desc())
        .limit(1)
    )


def test_world_clock_skips_idle_room_but_ticks_after_new_activity() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    old = utcnow() - timedelta(days=3)
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
        run_sheet["world_events"] = [
            {"id": "we_guard", "at_min": 5, "text": "远处傳來鐘聲。"}
        ]
        service.repo.update_run_sheet(session, room, run_sheet)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 0
        state["world_clock_last_tick_at"] = None
        service.repo.update_state(session, room, state)
        room.started_at = old
        room.created_at = old
        session.execute(
            update(Event).where(Event.room_id == room_id).values(created_at=old)
        )

    worker = WorldClockWorker(tick_seconds=0.01, minutes_per_tick=10)
    assert worker.run_once() == 0
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        assert state["world_clock_min"] == 0
        assert "we_guard" not in (state.get("world_events_fired") or [])

    # 新真实活动后恢复推进（仍按时间锚点 1 tick 节奏）。
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        repo = GameRepository()
        repo.append_event(
            session,
            room,
            "room.chat",
            "table",
            "table",
            "player",
            None,
            {"text": "我们继续调查。", "player_activity": True},
        )
    assert worker.run_once() >= 1
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        assert state["world_clock_min"] == 10
        assert "we_guard" in (state.get("world_events_fired") or [])
