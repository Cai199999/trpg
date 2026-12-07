from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.immersion_guard import is_explicit_refusal
from app.infrastructure.db.models import RoomMember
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
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_explicit_refusal_detection() -> None:
    assert is_explicit_refusal("我不玩了")
    assert is_explicit_refusal("不想继续了")
    assert not is_explicit_refusal("我继续调查")


def test_non_host_refusal_never_ends_room() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        member = session.scalar(
            select(RoomMember).where(
                RoomMember.room_id == room_id,
                RoomMember.profile_id == profile["id"],
            )
        )
        assert member is not None
        member.role = "player"

    first = service.act(room_id, "我不玩了", profile_id=profile["id"])
    second = service.act(room_id, "我不想继续了", profile_id=profile["id"])
    assert first.ended is False
    assert second.ended is False

    events = service.get_events(room_id)
    assert not any(event["type"] == "ending.guaranteed_entered" for event in events)
    refused = [event for event in events if event["type"] == "player.refused"]
    assert refused
    assert refused[-1]["payload"]["can_end"] is False


def test_first_refusal_stays_second_enters_guaranteed_ending() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    node_before = service.get_session(room_id, profile["id"]).state.get(
        "current_node_id"
    )

    first = service.act(room_id, "我不玩了", profile_id=profile["id"])
    assert first.ended is False
    assert first.state.get("current_node_id", "").startswith("recovery__")
    assert first.state.get("current_node_id") != node_before
    events = service.get_events(room_id)
    assert any(event["type"] == "player.refused" for event in events)
    assert any(event["type"] == "recovery.node.created" for event in events)
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    refusal = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "player_refusal"
    )
    assert refusal["extra"]["ended"] is False
    assert refusal["routing_decision"]["source"] == "refusal_replan"

    second = service.act(room_id, "我不想继续了", profile_id=profile["id"])
    assert second.ended is True
    events = service.get_events(room_id)
    types = [event["type"] for event in events]
    assert "ending.guaranteed_entered" in types
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    ended_refusal = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "player_refusal"
        and item["payload"]["extra"].get("ended") is True
    )
    assert ended_refusal["routing_decision"]["ended"] is True
