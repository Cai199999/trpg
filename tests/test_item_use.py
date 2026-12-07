import copy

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
    uses: int | None = 2,
    effects: list[dict] | None = None,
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
            uses_remaining=uses,
            effects=effects or [],
            visibility="public" if container == "public" else "personal",
        )
        return item.id


def _san(service: GameService, room_id: int) -> int:
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        return int((room_character.state_json or {})["derived"]["san"])


def _set_san(service: GameService, room_id: int, value: int) -> None:
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        sheet = copy.deepcopy(room_character.state_json or {})
        sheet.setdefault("derived", {})["san"] = value
        service.repo.update_character(session, room_character, sheet)


def _events(service: GameService, room_id: int, event_type: str) -> list[dict]:
    return [
        event for event in service.get_events(room_id) if event["type"] == event_type
    ]


def test_use_personal_item_applies_effect_and_consumes_uses() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _set_san(service, room_id, 40)
    item_id = _create_item(
        service,
        room_id,
        owner_profile_id=profile["id"],
        effects=[{"path": "derived.san", "op": "add", "value_expr": "1d3"}],
    )

    result = service.use_item(room_id, profile["id"], item_id)
    assert result["item"]["uses_remaining"] == 1
    assert result["item"]["status"] == "active"
    assert result["effect"]["verdict"]["status"] == "accepted"
    applied = result["effect"]["applied"][0]
    assert applied["field"] == "san"
    assert applied["before"] == 40
    assert _san(service, room_id) == applied["after"] == 40 + applied["total"]

    used = _events(service, room_id, "item.used")[-1]
    assert used["payload"]["item_id"] == item_id
    assert used["payload"]["uses_before"] == 2
    assert used["payload"]["uses_after"] == 1
    assert used["payload"]["effect_applied"]
    effects = _events(service, room_id, "effect.applied")
    assert any(event["payload"]["source_id"] == f"item:{item_id}" for event in effects)

    second = service.use_item(room_id, profile["id"], item_id)
    assert second["item"]["uses_remaining"] == 0
    assert second["item"]["status"] == "consumed"
    assert _events(service, room_id, "item.consumed")

    with pytest.raises(GameError):
        service.use_item(room_id, profile["id"], item_id)


def test_public_item_has_no_uses_and_can_be_used_by_any_member() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    item_id = _create_item(
        service,
        room_id,
        owner_profile_id=None,
        container="public",
        uses=None,
    )

    result = service.use_item(room_id, profile["id"], item_id)
    assert result["item"]["uses_remaining"] is None
    assert result["item"]["status"] == "active"
    assert result["effect"] is None
    used = _events(service, room_id, "item.used")[-1]
    assert used["payload"]["uses_before"] is None
    assert used["payload"]["uses_after"] is None
    assert not _events(service, room_id, "item.consumed")


def test_personal_item_cannot_be_used_by_other_profile() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    item_id = _create_item(
        service,
        room_id,
        owner_profile_id=_other_profile_id(),
    )

    with pytest.raises(GameError) as exc:
        service.use_item(room_id, profile["id"], item_id)
    assert "不是你的道具" in str(exc.value)
