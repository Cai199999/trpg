import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.domain.item_visibility import (
    node_participants,
    public_item_visible,
    record_node_participant,
)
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


def test_node_participants_are_recorded_and_checked() -> None:
    state: dict = {}
    record_node_participant(state, "kn_01", 7)
    record_node_participant(state, "kn_01", 9)
    assert node_participants(state, "kn_01") == {7, 9}
    assert public_item_visible(state, "kn_01", 7) is True
    assert public_item_visible(state, "kn_01", 8) is False
    # 无节点道具/旧数据保持全队可见。
    assert public_item_visible(state, None, 8) is True
    assert public_item_visible(state, "kn_02", 8) is True


def test_public_item_hidden_until_character_participates() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        state["node_participants"] = {"kn_01": [999999]}
        service.repo.update_state(session, room, state)
        item = service.repo.create_item(
            session,
            room,
            owner_profile_id=None,
            container="public",
            item_type="key_item",
            name="未发现的钟锤碎片",
            description="",
            uses_remaining=None,
            effects=[],
            visibility="public",
            node_id="kn_01",
        )
        item_id = item.id

    items = service.list_items(room_id, profile["id"])
    assert all(item["id"] != item_id for item in items)
    with pytest.raises(GameError) as exc:
        service.use_item(room_id, profile["id"], item_id)
    assert "发现" in str(exc.value)

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        state["node_participants"] = {"kn_01": [profile["id"]]}
        service.repo.update_state(session, room, state)

    items = service.list_items(room_id, profile["id"])
    assert any(item["id"] == item_id for item in items)
    used = service.use_item(room_id, profile["id"], item_id)
    assert used["item"]["id"] == item_id
