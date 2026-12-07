import copy

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import ItemInstance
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


def _set_san(service: GameService, room_id: int, value: int) -> None:
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        sheet = copy.deepcopy(room_character.state_json or {})
        sheet.setdefault("derived", {})["san"] = value
        service.repo.update_character(session, room_character, sheet)


def _san(service: GameService, room_id: int) -> int:
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        return int((room_character.state_json or {})["derived"]["san"])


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


def _item(service: GameService, room_id: int, item_id: int) -> ItemInstance | None:
    with db_session() as session:
        return service.repo.get_item(session, room_id, item_id)


def _events(service: GameService, room_id: int, event_type: str) -> list[dict]:
    return [
        event for event in service.get_events(room_id) if event["type"] == event_type
    ]


def test_room_end_rolls_back_item_effects_and_expires_items() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _set_san(service, room_id, 40)
    personal_id = _create_item(
        service,
        room_id,
        owner_profile_id=profile["id"],
        effects=[{"path": "derived.san", "op": "add", "value_expr": "1d3"}],
    )
    public_id = _create_item(
        service,
        room_id,
        owner_profile_id=None,
        container="public",
        uses=None,
    )

    used = service.use_item(room_id, profile["id"], personal_id)
    assert _san(service, room_id) == used["effect"]["applied"][0]["after"]
    assert _san(service, room_id) > 40

    service.end(room_id, profile_id=profile["id"])

    assert _san(service, room_id) == 40
    assert _item(service, room_id, personal_id).status == "expired"
    assert _item(service, room_id, public_id).status == "expired"
    assert _events(service, room_id, "effect.rolled_back")
    assert len(_events(service, room_id, "item.expired")) >= 2
    rollback = _events(service, room_id, "adventure.rollback_triggered")[-1]
    assert rollback["payload"]["item_count"] == 2
    assert rollback["payload"]["rolled_back"] >= 1
