import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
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


def _other_profile_id() -> int:
    return next(
        int(item["id"])
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )


def _create_item(
    service: GameService,
    room_id: int,
    *,
    owner_profile_id: int | None,
    container: str = "personal",
) -> int:
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        item = service.repo.create_item(
            session,
            room,
            owner_profile_id=owner_profile_id,
            container=container,
            item_type="key_item" if container == "public" else "session_item",
            name="测试道具",
            description="",
            uses_remaining=None if container == "public" else 1,
            effects=[],
            visibility="public" if container == "public" else "personal",
        )
        return item.id


def test_discard_personal_item_is_irreversible() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    item_id = _create_item(service, room_id, owner_profile_id=profile["id"])

    discarded = service.discard_item(room_id, profile["id"], item_id)
    assert discarded["status"] == "discarded"

    view = service.list_items(room_id, profile["id"])
    assert all(item["id"] != item_id for item in view)
    events = [
        event
        for event in service.get_events(room_id)
        if event["type"] == "item.discarded"
    ]
    assert events
    assert events[-1]["payload"]["item"]["id"] == item_id


def test_public_item_cannot_be_discarded_by_player() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    item_id = _create_item(service, room_id, owner_profile_id=None, container="public")

    with pytest.raises(GameError) as exc:
        service.discard_item(room_id, profile["id"], item_id)
    assert "公共背包" in str(exc.value)


def test_other_players_item_cannot_be_discarded() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    item_id = _create_item(service, room_id, owner_profile_id=_other_profile_id())

    with pytest.raises(GameError) as exc:
        service.discard_item(room_id, profile["id"], item_id)
    assert "不是你的道具" in str(exc.value)
