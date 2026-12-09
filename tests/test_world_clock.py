from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.world_clock_service import WorldClockWorker
from app.infrastructure.db.session import db_session


def test_world_clock_advances_without_player_action() -> None:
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
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        run_sheet = dict(room.run_sheet_json or {})
        run_sheet["world_events"] = [
            {"id": "we_test", "at_min": 5, "text": "远处传来钟声。"}
        ]
        service.repo.update_run_sheet(session, room, run_sheet)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 0
        service.repo.update_state(session, room, state)

    worker = WorldClockWorker(tick_seconds=0.01, minutes_per_tick=10)
    assert worker.run_once() >= 1

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert state["world_clock_min"] == 10
        assert "we_test" in state["world_events_fired"]
    events = service.get_events(room_id)
    assert any(
        event["type"] == "system.message"
        and event["payload"].get("world_event_id") == "we_test"
        for event in events
    )
