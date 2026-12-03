import pytest

from app.application.profile_service import ProfileService
from app.domain.errors import GameError
from app.infrastructure.db.models import Character
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _by_slot(profiles: list[dict], slot: str) -> dict:
    return next(profile for profile in profiles if profile["slot"] == slot)


def test_three_profiles_are_created_idempotently() -> None:
    service = ProfileService()

    first = service.ensure_profiles()
    second = service.ensure_profiles()

    assert [profile["slot"] for profile in first] == ["coc", "dnd", "custom"]
    assert [profile["id"] for profile in first] == [profile["id"] for profile in second]


def test_active_profile_can_be_switched() -> None:
    service = ProfileService()
    profiles = service.ensure_profiles()
    coc = _by_slot(profiles, "coc")
    custom = _by_slot(profiles, "custom")

    service.set_active_profile(coc["id"])
    assert service.me()["active_profile"]["id"] == coc["id"]

    service.set_active_profile(custom["id"])
    assert service.me()["active_profile"]["id"] == custom["id"]


def test_header_profile_must_belong_to_current_user() -> None:
    service = ProfileService()

    with pytest.raises(GameError) as exc:
        service.me(999999)
    assert exc.value.code == "PROFILE_NOT_FOUND"


def test_character_library_is_isolated_per_profile() -> None:
    service = ProfileService()
    profiles = service.ensure_profiles()
    coc = _by_slot(profiles, "coc")
    dnd = _by_slot(profiles, "dnd")

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        session.add(
            Character(
                owner_id=user.id,
                profile_id=coc["id"],
                ruleset_id="coc7e",
                ruleset_version="1.0",
                schema_version="1.0",
                content_pack_id="core_coc7e",
                content_pack_version="1.0.0",
                name="CoC 调查员",
                sheet_json={"name": "CoC 调查员"},
                status="active",
                version=1,
            )
        )
        session.add(
            Character(
                owner_id=user.id,
                profile_id=dnd["id"],
                ruleset_id="dnd5e_srd",
                ruleset_version="5.1",
                schema_version="1.0",
                content_pack_id="core_dnd5e_srd",
                content_pack_version="1.0.0",
                name="DnD 冒险者",
                sheet_json={"name": "DnD 冒险者"},
                status="active",
                version=1,
            )
        )

    coc_names = [item["name"] for item in service.list_characters(coc["id"])]
    dnd_names = [item["name"] for item in service.list_characters(dnd["id"])]

    assert "CoC 调查员" in coc_names
    assert "DnD 冒险者" not in coc_names
    assert "DnD 冒险者" in dnd_names
    assert "CoC 调查员" not in dnd_names
