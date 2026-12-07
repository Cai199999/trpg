import uuid

import pytest
from sqlalchemy import select

from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import Profile
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def test_profile_slot_must_match_room_ruleset() -> None:
    profiles = _profiles()
    with pytest.raises(GameError) as exc:
        RoomService().create_room(
            RoomCreateSpec(
                profile_id=profiles["custom"]["id"],
                ruleset_id="coc7e",
                content_pack_id="core_coc7e",
                module_id="the_thirteenth_bell",
                character={"source": "pregen", "id": "reporter"},
            )
        )
    assert exc.value.code == "PROFILE_MODE_MISMATCH"


def test_deployment_mode_rejects_other_game(monkeypatch) -> None:
    profiles = _profiles()
    monkeypatch.setattr(settings, "app_mode", "custom")
    with pytest.raises(GameError) as exc:
        RoomService().create_room(
            RoomCreateSpec(
                profile_id=profiles["custom"]["id"],
                ruleset_id="dnd5e_srd",
                content_pack_id="core_dnd5e_srd",
                module_id="the_grey_stone_oath",
                character={"source": "pregen", "id": "ranger"},
            )
        )
    assert exc.value.code == "MODE_DEPLOYMENT_MISMATCH"


def test_deployment_mode_only_exposes_one_profile(monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_mode", "dnd")
    profiles = ProfileService().ensure_profiles()
    assert [profile["slot"] for profile in profiles] == ["dnd"]

    me = ProfileService().me()
    assert [profile["slot"] for profile in me["profiles"]] == ["dnd"]
    assert me["active_profile"]["slot"] == "dnd"


def test_deployment_mode_filters_ruleset_and_content_catalog(
    client, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "app_mode", "coc")

    rulesets = client.get("/api/v1/rulesets").json()["items"]
    assert [item["id"] for item in rulesets] == ["coc7e"]

    packs = client.get("/api/v1/content-packs").json()["items"]
    assert packs
    assert all(pack["ruleset_id"] == "coc7e" for pack in packs)

    dnd_pack = ContentPackLoader().get("core_dnd5e_srd")
    response = client.get(
        f"/api/v1/content-packs/{dnd_pack.id}/{dnd_pack.version}"
        f"/modules/{next(iter(dnd_pack.modules))}"
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODE_DEPLOYMENT_MISMATCH"


def test_deployment_mode_registration_creates_only_one_profile(
    client, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "app_mode", "coc")
    email = f"coc-only-{uuid.uuid4().hex[:8]}@example.com"
    account = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "单模式"},
    ).json()
    assert [profile["slot"] for profile in account["profiles"]] == ["coc"]
    with db_session() as session:
        rows = session.scalars(
            select(Profile).where(Profile.user_id == account["user"]["id"])
        ).all()
        assert [profile.slot for profile in rows] == ["coc"]


def test_deployment_mode_rejects_other_profile(monkeypatch) -> None:
    ProfileService().ensure_profiles()
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        coc = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "coc")
        )
        assert coc is not None
        coc_id = coc.id
    monkeypatch.setattr(settings, "app_mode", "custom")
    with pytest.raises(GameError) as exc:
        ProfileService().me(coc_id)
    # 独立部署下其他模式档案对当前进程不可见。
    assert exc.value.code == "PROFILE_NOT_FOUND"
