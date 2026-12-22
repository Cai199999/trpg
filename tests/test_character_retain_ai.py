from fastapi.testclient import TestClient

from app.application.narration_guard import NarrationGuard
from app.infrastructure.db.models import Character, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from support import inline_character


def _profile(client: TestClient, slot: str = "custom") -> dict:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return next(item for item in items if item["slot"] == slot)


def _create_room(client: TestClient, profile_id: int) -> int:
    view = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile_id,
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["urban_legend", "investigation", "dark"],
            "character": inline_character(),
        },
    ).json()
    return view["session_id"]


def test_character_creation_records_origin(client: TestClient) -> None:
    profile = _profile(client)
    form = client.get(f"/api/v1/me/characters/form?profile_id={profile['id']}").json()
    sheet = dict(form["default_sheet"])
    sheet["name"] = "房间内新建"

    created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profile["id"],
            "name": "房间内新建",
            "sheet": sheet,
            "origin": "room",
        },
    ).json()

    assert created["origin"] == "room"
    assert created["tags"] == []


def test_retain_character_after_game_and_lock_agent(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])

    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        room.status = "ended"
        room.ended_at = room.updated_at
        member = GameRepository().get_member_by_profile(session, room_id, profile["id"])
        room_character = GameRepository().get_room_character_for_member(
            session, room.id, member.id
        )
        expected_sheet = dict(room_character.state_json or room_character.snapshot_json)

    retained = client.post(
        f"/api/v1/rooms/{room_id}/retain-character",
        json={"profile_id": profile["id"]},
    ).json()

    assert retained["origin"] == "retained"
    assert retained["retained"] is True
    assert "retained" in retained["tags"]
    with db_session() as session:
        character = session.get(Character, retained["id"])
        assert character is not None
        expected_sheet["adventure_count"] = 0
        # 赛后保留角色也遵守同档案主题色不重复，可能在入库时获得新主题色。
        expected_sheet.pop("theme_color", None)
        actual_sheet = dict(character.sheet_json)
        actual_sheet.pop("theme_color", None)
        assert actual_sheet == expected_sheet
        assert character.sheet_json.get("theme_color")
        assert character.origin == "retained"
        assert character.tags_json == ["retained"]

    listed = client.get(f"/api/v1/me/characters?profile_id={profile['id']}").json()[
        "items"
    ]
    saved = next(item for item in listed if item["id"] == retained["id"])
    assert saved["last_adventure"]["room_id"] == room_id
    assert saved["last_adventure"]["title"]

    locked = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "帮我改一下背景"}],
            "draft": retained.get("sheet", {}),
            "character_id": retained["id"],
        },
    )
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "CHARACTER_RETAINED_LOCKED"


def test_room_character_form_uses_agent_minimums_and_allows_unspent_points(
    client: TestClient,
) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])

    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form?profile_id={profile['id']}"
    ).json()

    requirements = form["requirements"]
    assert requirements["source"] == "ai_gm"
    assert requirements["minimums"]["str"] == 8
    assert requirements["minimums"]["int"] == 8
    assert requirements["recommended"]["str"] == 8
    assert isinstance(requirements["party"], list)
    assert requirements["points_total"] == 20
    assert requirements["points_remaining"] == 20
    # 不继承预设：技能为空，属性从最低值开始。
    assert form["base_sheet"]["skills"] == {}
    assert form["base_sheet"]["attributes"] == requirements["minimums"]
    assert form["base_sheet"]["secret_line"] == ""
    assert form["avatar_options"]
    field_paths = [
        field["path"]
        for section in form["form"]["sections"]
        for field in section["fields"]
    ]
    assert "secret_line" in field_paths

    sheet = dict(form["base_sheet"])
    sheet["name"] = "最低属性角色"
    saved = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile["id"], "sheet": sheet},
    )
    assert saved.status_code == 200
    assert saved.json()["character"]["name"] == "最低属性角色"
    assert saved.json()["created_character_id"]
    # 点数没有用完也可以保存。
    assert requirements["points_remaining"] > 0

    too_low = dict(form["base_sheet"])
    too_low["name"] = "属性不足"
    too_low["attributes"] = dict(
        requirements["minimums"], str=requirements["minimums"]["str"] - 1
    )
    rejected = client.post(
        f"/api/v1/rooms/{room_id}/characters",
        json={"profile_id": profile["id"], "sheet": too_low},
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "CHARACTER_POINTS_INVALID"


def test_room_character_agent_detects_minimums(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form?profile_id={profile['id']}"
    ).json()

    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "我叫铁头，想扮演一个地下打手"}],
            "draft": form["base_sheet"],
            "room_id": room_id,
        },
    ).json()

    assert reply["sheet"]["name"] == "铁头"
    minimums = form["requirements"]["minimums"]
    for key, minimum in minimums.items():
        assert reply["sheet"]["attributes"][key] >= minimum
    assert reply["sheet"]["attributes"]["str"] > minimums["str"]
    assert reply["sheet"]["secret_line"]
    assert reply["points"]["remaining"] >= 0


def test_character_agent_generates_avatar_as_tool(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form?profile_id={profile['id']}"
    ).json()
    draft = dict(form["base_sheet"])
    draft["name"] = "林默"
    draft["occupation"] = "记者"

    reply = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "帮我生成一个头像"}],
            "draft": draft,
            "room_id": room_id,
        },
    ).json()

    assert reply["sheet"]["avatar"].startswith("data:image/svg+xml;base64,")
    assert any(call.get("tool") == "generate_avatar" for call in reply["tool_calls"])


def test_host_can_add_and_remove_ai_member_in_lobby(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])

    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={"profile_id": profile["id"], "name": "灯塔助手"},
    ).json()
    ai_members = [member for member in added["members"] if member["is_ai"]]
    assert len(ai_members) == 1
    # 生成式故事 AI 角色由角色 Agent 完整创建；可见信息展示，完整卡隐藏。
    assert ai_members[0]["ready"] is True
    assert ai_members[0]["character_hidden"] is True
    assert ai_members[0]["character_name"]
    assert ai_members[0]["display_name"] == ai_members[0]["character_name"]
    assert ai_members[0]["character_occupation"]
    assert ai_members[0]["pending_character"] is False

    removed = client.delete(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_members[0]['member_id']}"
        f"?profile_id={profile['id']}"
    ).json()
    assert all(not member["is_ai"] for member in removed["members"])


def test_narration_guard_redacts_character_secret_line() -> None:
    result = NarrationGuard().inspect(
        "你其实是来偷灯塔的，对吗？",
        {},
        private_terms=["来偷灯塔"],
    )

    assert "来偷灯塔" not in result.text
    assert "character_secret_line" in result.issues


def test_character_idempotency_includes_origin_and_tags(client: TestClient) -> None:
    profile = _profile(client)
    form = client.get(f"/api/v1/me/characters/form?profile_id={profile['id']}").json()
    sheet = dict(form["base_sheet"])
    sheet["name"] = "幂等测试"
    payload = {
        "profile_id": profile["id"],
        "name": "幂等测试",
        "sheet": sheet,
        "origin": "lobby",
    }
    first = client.post("/api/v1/me/characters", json=payload).json()
    second = client.post("/api/v1/me/characters", json=payload).json()
    assert first["id"] == second["id"]

    with db_session() as session:
        character = session.get(Character, first["id"])
        character.tags_json = ["retained"]

    third = client.post("/api/v1/me/characters", json=payload).json()
    assert third["id"] != first["id"]


def test_character_detail_favorite_and_delete_lock(client: TestClient) -> None:
    profile = _profile(client)
    form = client.get(f"/api/v1/me/characters/form?profile_id={profile['id']}").json()
    sheet = dict(form["base_sheet"])
    sheet["name"] = "收藏测试"
    created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profile["id"],
            "name": "收藏测试",
            "sheet": sheet,
            "origin": "lobby",
        },
    ).json()

    detail = client.get(
        f"/api/v1/me/characters/{created['id']}?profile_id={profile['id']}"
    ).json()
    assert detail["sheet"]["name"] == "收藏测试"

    favorite = client.put(
        f"/api/v1/me/characters/{created['id']}/favorite",
        json={"profile_id": profile["id"], "favorite": True},
    ).json()
    assert favorite["favorite"] is True

    blocked = client.delete(
        f"/api/v1/me/characters/{created['id']}?profile_id={profile['id']}"
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "CHARACTER_FAVORITE_LOCKED"

    client.put(
        f"/api/v1/me/characters/{created['id']}/favorite",
        json={"profile_id": profile["id"], "favorite": False},
    )
    deleted = client.delete(
        f"/api/v1/me/characters/{created['id']}?profile_id={profile['id']}"
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_agent_auto_fits_points_and_fills_basic_fields(client: TestClient) -> None:
    from app.application.character_agent_service import CharacterAgentService

    profile = _profile(client)
    room_id = _create_room(client, profile["id"])
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form?profile_id={profile['id']}"
    ).json()
    requirements = form["requirements"]
    service = CharacterAgentService()
    sheet = dict(form["base_sheet"])
    sheet["attributes"] = {key: 90 for key in requirements["minimums"]}
    fitted, changed = service._fit_room_points(sheet, requirements)
    assert changed is True
    points = service.character_service.attribute_points(fitted, requirements)
    assert points["remaining"] >= 0

    filled = service._fill_basic_fields(
        fitted,
        "custom",
        [{"role": "user", "content": "我叫铁头，想扮演一个贪财的地下打手"}],
    )
    assert filled["name"] == "铁头"
    assert filled["occupation"] == "地下打手"
    assert filled["story"]
    assert filled["secret_line"]
