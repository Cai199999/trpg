import pytest

from support import inline_character
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.infrastructure.db.models import Character
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.custom_d100.common import clone_default_character


def _custom_profile() -> dict:
    return next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == "custom"
    )


def _create_custom_room(
    version: str | None = None, character: dict | None = None
) -> int:
    profile = _custom_profile()
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            ruleset_version=version,
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character=character or inline_character(),
        )
    )


def test_new_custom_room_defaults_to_v2() -> None:
    room_id = _create_custom_room()
    view = GameService().get_session(room_id)

    assert view.ruleset["version"] == "2.0"
    assert view.ruleset["engine_key"] == "custom_d100_v2"
    assert view.state["current_node_id"] == "kn_draft"


def test_old_custom_room_stays_on_v1() -> None:
    old_room = _create_custom_room("1.0")
    new_room = _create_custom_room()

    old_view = GameService().get_session(old_room)
    new_view = GameService().get_session(new_room)

    assert old_view.ruleset["version"] == "1.0"
    assert old_view.ruleset["engine_key"] == "custom_d100_v1"
    assert new_view.ruleset["version"] == "2.0"
    # 新建默认版本变化不影响旧房间。
    assert GameService().get_session(old_room).ruleset["version"] == "1.0"


def test_unsupported_version_is_rejected() -> None:
    with pytest.raises(GameError) as exc:
        _create_custom_room("9.9")
    assert exc.value.code == "RULESET_VERSION_NOT_SUPPORTED"


def test_character_from_old_version_cannot_join_new_room() -> None:
    profile = _custom_profile()
    with db_session() as db:
        user = GameRepository().get_or_create_demo_user(db)
        character = Character(
            owner_id=user.id,
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            ruleset_version="1.0",
            schema_version="0.1",
            content_pack_id="custom_lighthouse",
            content_pack_version="1.0.0",
            name="旧版记者",
            sheet_json=clone_default_character(),
            status="active",
            version=1,
        )
        db.add(character)
        db.flush()
        character_id = character.id

    with pytest.raises(GameError) as exc:
        _create_custom_room(
            "2.0",
            character={"source": "library", "character_id": character_id},
        )
    assert exc.value.code == "CHARACTER_RULESET_MISMATCH"
