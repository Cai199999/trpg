from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_service import StoryService
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def test_story_instances_are_distinct_per_seed() -> None:
    module = (
        ContentPackLoader().get("custom_lighthouse", "1.0.0").module("lighthouse_30")
    )
    service = StoryService()

    first = service.instantiate(module.data, seed=11)
    second = service.instantiate(module.data, seed=22)

    assert first["instance"]["id"] != second["instance"]["id"]
    assert first["opening"] != second["opening"]
    assert "本局细节" in first["opening"]


def test_room_gets_its_own_story_instance() -> None:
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

    with db_session() as session:
        room = GameRepository().get_room(session, room_id)
        assert room is not None
        instance = room.run_sheet_json["instance"]
        assert instance["id"].startswith("lighthouse_30-")
        assert instance["detail"]
        assert "本局细节" in room.run_sheet_json["opening"]
        assert room.state_json["story_instance_id"] == instance["id"]
