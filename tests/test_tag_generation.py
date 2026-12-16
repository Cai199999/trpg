from fastapi.testclient import TestClient
from sqlalchemy import select

from app.application.story_generator_service import StoryGeneratorService
from app.infrastructure.db.models import Character, Profile, Room
from app.infrastructure.db.repositories.lobby import LobbyRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.custom_d100.v1 import CustomD100V1


def _second_profile(client: TestClient) -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "test2")
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test2",
                family="custom",
                display_name="玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _profiles(client: TestClient) -> dict[str, dict]:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return {profile["slot"]: profile for profile in items}


def _custom_profile(client: TestClient) -> dict:
    return _profiles(client)["custom"]


def test_generator_builds_valid_tagged_run_sheet() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=45,
        character={
            "name": "艾琳",
            "background": {"personal_description": "追查钟楼失踪案的记者"},
        },
        seed=7,
    )

    assert "都市怪谈" in generated["premise"]
    assert "调查" in generated["premise"]
    assert "艾琳" in generated["premise"]
    assert "追查钟楼失踪案" in generated["premise"]
    assert "·" not in generated["title"]
    assert generated["title"] not in {"都市怪谈·调查", "悬疑·调查"}
    # 45 分钟：10–12 个定义节点，单局经过 7 个。
    assert 10 <= len(generated["key_nodes"]) <= 12
    assert any(node.get("links") for node in generated["key_nodes"])
    assert len(generated["endings"]) >= 4
    assert generated["mock_script"]["stages"]
    # 每局至少有一件现场关键道具和一件能影响属性的消耗品。
    assert any(node.get("key_items") for node in generated["key_nodes"])
    session_items = [
        item
        for node in generated["key_nodes"]
        for item in (node.get("session_items") or [])
    ]
    assert session_items
    assert any(item.get("effects") for item in session_items)
    requirements = generated["character_requirements"]
    assert requirements["minimums"]
    assert requirements["recommended"]
    assert requirements["party"]
    assert all(
        item["at_least"] >= 1 and item["attribute"] for item in requirements["party"]
    )
    assert generated["tags"] == ["urban_legend", "investigation", "dark"]
    assert CustomD100V1().validate_run_sheet(generated).ok


def test_generator_scales_node_count_by_duration() -> None:
    service = StoryGeneratorService()
    ranges = {30: (3, 5), 45: (10, 12), 60: (12, 15)}

    for minutes, (low, high) in ranges.items():
        generated = service.generate(
            ruleset_id="custom_d100",
            ruleset_version="2.0",
            character_schema_version="2.0",
            tags=["mystery", "investigation", "dark"],
            difficulty="standard",
            duration_min=minutes,
            seed=7,
        )
        count = len(generated["key_nodes"])
        assert low <= count <= high, (minutes, count)
        assert generated["scene"]["zones"]


def test_node_budget_is_seeded_within_duration_range() -> None:
    service = StoryGeneratorService()
    ranges = {30: (3, 5), 45: (10, 12), 60: (12, 15)}

    for minutes, (low, high) in ranges.items():
        # 同一种子可复现。
        assert service._node_budget(minutes, 7) == service._node_budget(minutes, 7)
        counts = {service._node_budget(minutes, seed) for seed in range(60)}
        assert counts <= set(range(low, high + 1))
        assert len(counts) >= 2


def test_dnd_generation_defaults_to_fantasy_and_grid_map() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="dnd5e_srd",
        ruleset_version="5.1",
        character_schema_version="1.0",
        tags=[],
        difficulty="standard",
        duration_min=30,
        seed=7,
    )

    assert "奇幻" in generated["premise"]
    assert "悬疑" not in generated["premise"]
    assert generated["scene"]["map_mode"] == "grid"
    assert generated["scene"]["grid"]["width"] == 12


def test_create_generated_room_with_settings_and_play(
    client: TestClient,
) -> None:
    profile = _custom_profile(client)
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["urban_legend", "investigation", "dark"],
            "difficulty": "standard",
            "time_target_min": 45,
            "visibility": "private",
            "allow_late_join": True,
            "allow_custom_character": False,
            "character": {"source": "pregen", "id": "reporter"},
        },
    )

    assert response.status_code == 200
    view = response.json()
    room_id = view["session_id"]
    assert view["status"] == "lobby"
    assert view["target_min"] == 45
    assert view["module"]["id"].startswith("generated_")

    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert room.story_source == "generated"
        assert room.visibility == "private"
        assert room.allow_late_join is True
        assert room.allow_custom_character is False
        assert room.tags_json == ["urban_legend", "investigation", "dark"]
        assert room.run_sheet_json["tags"] == [
            "urban_legend",
            "investigation",
            "dark",
        ]

    client.post(f"/api/v1/rooms/{room_id}/start")
    # 多拍场景：45 分钟故事由 10–12 个节点组成，每个节点 2–3 拍，
    # 单次检定不再直接推进整幕。
    actions = [
        "我调查现场",
        "我继续追查",
        "我检查下一处痕迹",
        "我深入调查",
        "我翻看旧档案",
        "我询问知情者",
        "我沿着线索继续走",
        "我面对真相",
        "我选择离开这里",
    ]
    view = {}
    for index in range(40):
        action = f"{actions[index % len(actions)]}（第 {index + 1} 次）"
        view = client.post(
            f"/api/v1/rooms/{room_id}/actions", json={"text": action}
        ).json()
        if view.get("ended"):
            break
    assert view["ended"] is True
    assert view["ending"]


def test_private_room_is_hidden_from_other_profiles(
    client: TestClient,
) -> None:
    profile = _custom_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["mystery"],
            "visibility": "private",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    room_id = created["session_id"]
    repo = LobbyRepository()

    with db_session() as session:
        own_rooms = repo.list_open_rooms(
            session, "custom_d100", profile_id=profile["id"], limit=100
        )
        other_rooms = repo.list_open_rooms(
            session, "custom_d100", profile_id=999999, limit=100
        )

    assert any(room["id"] == room_id for room in own_rooms)
    assert all(room["id"] != room_id for room in other_rooms)


def test_late_join_and_custom_card_policy(client: TestClient) -> None:
    profile = _custom_profile(client)
    second = _second_profile(client)

    closed = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["mystery"],
            "allow_late_join": False,
            "allow_custom_character": False,
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    closed_id = closed["session_id"]
    client.post(f"/api/v1/rooms/{closed_id}/start")

    late = client.post(
        f"/api/v1/rooms/{closed_id}/join",
        json={"profile_id": second, "character": {"source": "pregen"}},
    )
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "LATE_JOIN_CLOSED"

    open_room = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["mystery"],
            "allow_late_join": True,
            "allow_custom_character": False,
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    open_id = open_room["session_id"]

    form = client.get(f"/api/v1/me/characters/form?profile_id={profile['id']}").json()
    # test2 档案不是正式模式槽位，直接建一条属于它的角色库记录，
    # 用来验证“不允许自带卡”策略。
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        own_character = Character(
            owner_id=user.id,
            profile_id=second,
            ruleset_id=form["ruleset"]["id"],
            ruleset_version=form["ruleset"]["version"],
            schema_version="2.0",
            content_pack_id="custom_lighthouse",
            content_pack_version="1.0.0",
            name="自带卡",
            sheet_json=form["default_sheet"],
            origin="lobby",
            tags_json=[],
            status="active",
            version=1,
        )
        session.add(own_character)
        session.flush()
        own_character_id = own_character.id

    custom_card = client.post(
        f"/api/v1/rooms/{open_id}/join",
        json={
            "profile_id": second,
            "character": {
                "source": "library",
                "character_id": own_character_id,
            },
        },
    )
    assert custom_card.status_code == 409
    assert custom_card.json()["error"]["code"] == "CHARACTER_POLICY"

    # 同一个“不允许自带卡”的房间，允许房间内新建（inline）。
    joined = client.post(
        f"/api/v1/rooms/{open_id}/join",
        json={
            "profile_id": second,
            "character": {
                "source": "inline",
                "sheet": form["default_sheet"],
            },
        },
    )
    assert joined.status_code == 200
