from fastapi.testclient import TestClient

from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Character
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profiles(client: TestClient) -> dict[str, dict]:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return {profile["slot"]: profile for profile in items}


def _lobby(client: TestClient, profile: dict) -> dict:
    response = client.get("/api/v1/me/lobby", params={"profile_id": profile["id"]})
    assert response.status_code == 200
    return response.json()


def test_lobby_pregen_has_preview_fields(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _lobby(client, profiles["coc"])["lobby"]

    pregen = coc["pregen"]
    assert pregen is not None
    assert pregen["id"] and pregen["name"]
    assert "avatar" in pregen
    assert "occupation" in pregen
    assert "background" in pregen


def test_three_lobbies_have_distinct_style_tags_and_panel(
    client: TestClient,
) -> None:
    profiles = _profiles(client)

    coc = _lobby(client, profiles["coc"])["lobby"]
    dnd = _lobby(client, profiles["dnd"])["lobby"]
    custom = _lobby(client, profiles["custom"])["lobby"]

    assert coc["title"] == "CoC 大厅"
    assert dnd["title"] == "DnD 大厅"
    assert custom["title"] == "自定义大厅"

    assert coc["background"] == "coc"
    assert dnd["background"] == "dnd"
    assert custom["background"] == "custom"

    assert "宇宙恐怖" in coc["tags"]
    assert "奇幻" in dnd["tags"]
    assert "悬疑" in custom["tags"]

    assert coc["character_panel"]["template"] == "coc7e.v1"
    assert dnd["character_panel"]["template"] == "dnd5e_srd.v1"
    assert custom["character_panel"]["template"] == "custom_d100.v1"

    assert coc["module"]["id"] == "the_thirteenth_bell"
    assert dnd["module"]["id"] == "the_grey_stone_oath"
    assert custom["module"]["id"] == "lighthouse_30"

    assert coc["official_presets"][0]["id"] == "the_thirteenth_bell"
    assert dnd["official_presets"][0]["id"] == "the_grey_stone_oath"
    assert custom["official_presets"][0]["id"] == "lighthouse_30"
    assert coc["official_presets"][0]["content_pack_id"] == "core_coc7e"
    assert dnd["content_pack"]["id"] == "core_dnd5e_srd"
    assert isinstance(coc["rooms"], list)
    assert "element" in coc["tag_catalog"]["catalog"]
    assert "mechanic" in coc["tag_catalog"]["catalog"]

    coc_tags = {
        tag["id"] for tags in coc["tag_catalog"]["catalog"].values() for tag in tags
    }
    dnd_tags = {
        tag["id"] for tags in dnd["tag_catalog"]["catalog"].values() for tag in tags
    }
    custom_tags = {
        tag["id"] for tags in custom["tag_catalog"]["catalog"].values() for tag in tags
    }
    assert "cosmic_horror" in coc_tags
    assert "fantasy" not in coc_tags
    assert "fantasy" in dnd_tags
    assert "cosmic_horror" not in dnd_tags
    assert "cyberpunk" in custom_tags
    assert "cult" not in coc_tags
    assert "cult" not in dnd_tags
    assert "cult" not in custom_tags


def test_lobby_lists_only_same_ruleset_rooms(client: TestClient) -> None:
    profiles = _profiles(client)
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profiles["dnd"]["id"],
            ruleset_id="dnd5e_srd",
            content_pack_id="core_dnd5e_srd",
            module_id="the_grey_stone_oath",
            character={"source": "pregen", "id": "ranger"},
        )
    )

    dnd = _lobby(client, profiles["dnd"])["lobby"]
    coc = _lobby(client, profiles["coc"])["lobby"]

    dnd_room = next(room for room in dnd["rooms"] if room["id"] == room_id)
    assert dnd_room["mine"] is True
    assert dnd_room["member_count"] == 1
    assert all(room["id"] != room_id for room in coc["rooms"])


def test_graveyard_is_only_enabled_for_dnd_and_custom(
    client: TestClient,
) -> None:
    profiles = _profiles(client)

    coc = _lobby(client, profiles["coc"])["lobby"]
    dnd = _lobby(client, profiles["dnd"])["lobby"]
    custom = _lobby(client, profiles["custom"])["lobby"]

    assert coc["features"]["graveyard"] is False
    assert dnd["features"]["graveyard"] is True
    assert custom["features"]["graveyard"] is True
    assert coc["graveyard"] == []


def test_dead_characters_appear_in_dnd_graveyard_but_not_coc(
    client: TestClient,
) -> None:
    profiles = _profiles(client)

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        session.add(
            Character(
                owner_id=user.id,
                profile_id=profiles["dnd"]["id"],
                ruleset_id="dnd5e_srd",
                ruleset_version="5.1",
                schema_version="1.0",
                name="已故冒险者",
                sheet_json={"name": "已故冒险者"},
                status="dead",
                version=1,
            )
        )
        session.add(
            Character(
                owner_id=user.id,
                profile_id=profiles["coc"]["id"],
                ruleset_id="coc7e",
                ruleset_version="1.0",
                schema_version="1.0",
                name="不应出现的调查员",
                sheet_json={"name": "不应出现的调查员"},
                status="dead",
                version=1,
            )
        )

    dnd = _lobby(client, profiles["dnd"])["lobby"]
    coc = _lobby(client, profiles["coc"])["lobby"]

    assert any(item["name"] == "已故冒险者" for item in dnd["graveyard"])
    assert all(item["name"] != "不应出现的调查员" for item in coc["graveyard"])
    assert coc["graveyard"] == []
    assert any(item["name"] == "已故冒险者" for item in dnd["characters"])


def test_lobby_rejects_unknown_profile(client: TestClient) -> None:
    response = client.get("/api/v1/me/lobby", params={"profile_id": 999999})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROFILE_NOT_FOUND"
