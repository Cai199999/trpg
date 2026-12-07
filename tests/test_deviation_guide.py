from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings


def _custom_room() -> tuple[int, dict]:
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
    return room_id, profile


def test_deviation_triggers_hint_without_waiting_for_turns(monkeypatch) -> None:
    monkeypatch.setattr(settings, "hint_idle_seconds", 0)
    monkeypatch.setattr(settings, "hint_turns", 99)
    room_id, profile = _custom_room()
    service = GameService()
    service.start(room_id)

    service.act(room_id, "我四处看看", profile_id=profile["id"])
    service.act(room_id, "我离开这里", profile_id=profile["id"])

    events = service.get_events(room_id)
    hints = [event for event in events if event["type"] == "hint.offered"]
    assert hints
    assert hints[-1]["payload"]["guide_trigger"] == "deviation"
    assert hints[-1]["payload"]["guide_strategy"] == "standard"
    assert hints[-1]["payload"]["guide_action"] == "info"

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
        and item["payload"].get("player_input") == "我离开这里"
    )
    assert action["extra"]["guide"]["trigger"] == "deviation"


def test_non_deviation_does_not_bypass_turn_gate(monkeypatch) -> None:
    monkeypatch.setattr(settings, "hint_idle_seconds", 0)
    monkeypatch.setattr(settings, "hint_turns", 99)
    room_id, profile = _custom_room()
    service = GameService()
    service.start(room_id)

    service.act(room_id, "我四处看看", profile_id=profile["id"])
    service.act(room_id, "我调查地下室的门", profile_id=profile["id"])

    events = service.get_events(room_id)
    assert not any(event["type"] == "hint.offered" for event in events)
