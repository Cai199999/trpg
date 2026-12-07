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
    name: str,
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
            name=name,
            description="",
            uses_remaining=None if container == "public" else 1,
            effects=[],
            visibility="public" if container == "public" else "personal",
        )
        return item.id


def test_host_can_view_all_players_items() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    own_id = _create_item(
        service,
        room_id,
        owner_profile_id=profile["id"],
        name="我的道具",
    )
    other_id = _create_item(
        service,
        room_id,
        owner_profile_id=_other_profile_id(),
        name="别人的道具",
    )
    public_id = _create_item(
        service,
        room_id,
        owner_profile_id=None,
        container="public",
        name="公共道具",
    )

    all_items = service.list_items(room_id, profile["id"], all_players=True)
    ids = {item["id"] for item in all_items}
    assert {own_id, other_id, public_id} <= ids
    mine = next(item for item in all_items if item["id"] == own_id)
    assert "owner_name" in mine

    player_items = service.list_items(room_id, profile["id"])
    player_ids = {item["id"] for item in player_items}
    assert own_id in player_ids
    assert public_id in player_ids
    assert other_id not in player_ids


def test_non_host_cannot_request_all_players() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    with pytest.raises(GameError):
        service.list_items(room_id, _other_profile_id(), all_players=True)
