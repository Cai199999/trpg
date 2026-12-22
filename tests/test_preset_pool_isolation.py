"""预设角色池隔离与生成式故事默认待确认角色回归。"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.lobby_service import LobbyService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from support import inline_character


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "test_pool_second"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test_pool_second",
                family="custom",
                display_name="池隔离玩家",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _create_preset_room(profile_id: int, module_id: str, character=None) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id=module_id,
            character=character,
        )
    )


def _create_generated_room(profile_id: int, character=None) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation"],
            character=character,
        )
    )


def test_preset_pool_scoped_to_story_and_window_is_public_sanitized() -> None:
    profiles = _profiles()
    coc = profiles["coc"]
    bell_room = _create_preset_room(coc["id"], "the_thirteenth_bell")
    castle_room = _create_preset_room(coc["id"], "the_sleepless_castle")

    with db_session() as session:
        bell = session.get(Room, bell_room)
        castle = session.get(Room, castle_room)
        bell_ids = [
            item["id"] for item in bell.state_json["preset_character_pool"]
        ]
        castle_ids = [
            item["id"] for item in castle.state_json["preset_character_pool"]
        ]
        assert set(bell_ids) == {"reporter_secret", "reporter", "doctor"}
        assert set(castle_ids) == {
            "william_harper",
            "ada_morrow",
            "lucas_fenn",
            "mara_voss",
        }
        assert set(bell_ids).isdisjoint(castle_ids)
        # 每个房间保存完整独立快照，但两份快照必须是不同对象。
        bell_pool = copy.deepcopy(bell.state_json["preset_character_pool"])
        assert any("sheet" in item for item in bell_pool)
        bell_pool[0]["name"] = "被本房间修改"
        bell.state_json = {
            **(bell.state_json or {}),
            "preset_character_pool": bell_pool,
        }
        assert (
            castle.state_json["preset_character_pool"][0]["name"] != "被本房间修改"
        )
        session.flush()

    view = GameService().get_session(bell_room, profile_id=coc["id"])
    public_pool = view.state["preset_character_pool"]
    assert [item["id"] for item in public_pool] == bell_ids
    assert all("sheet" not in item for item in public_pool)
    assert public_pool[0]["name"] == "被本房间修改"

    lobby = LobbyService().get_lobby(coc["id"])["lobby"]
    by_preset = {item["id"]: item for item in lobby["official_presets"]}
    assert {
        item["id"] for item in by_preset["the_thirteenth_bell"]["pregens"]
    } == set(bell_ids)
    assert {
        item["id"] for item in by_preset["the_sleepless_castle"]["pregens"]
    } == set(castle_ids)


def test_preset_story_cannot_use_another_story_pool() -> None:
    coc = _profiles()["coc"]
    with pytest.raises(GameError) as exc:
        _create_preset_room(
            coc["id"],
            "the_thirteenth_bell",
            {"source": "pregen", "id": "william_harper"},
        )
    assert exc.value.code == "CHARACTER_NOT_FOUND"


def test_preset_ai_only_picks_from_room_pool() -> None:
    coc = _profiles()["coc"]
    room_id = _create_preset_room(coc["id"], "the_thirteenth_bell")
    service = RoomService()
    first_ai = service.add_ai_member(room_id, coc["id"])
    second_ai = service.add_ai_member(room_id, coc["id"])
    third_ai = service.add_ai_member(room_id, coc["id"])
    view = GameService().get_session(room_id, profile_id=coc["id"])
    by_id = {item["member_id"]: item for item in view.members}
    assert by_id[first_ai]["character_name"] == "艾琳·布莱克"
    assert by_id[second_ai]["character_name"] == "托马斯·格雷"
    assert by_id[third_ai]["pending_character"] is True
    assert all(
        by_id[member_id]["character_name"]
        not in {"威廉·哈珀", "艾达·莫罗", "卢卡斯·费恩", "玛拉·沃斯"}
        for member_id in (first_ai, second_ai)
    )


def test_generated_room_has_empty_pool_and_pending_players_by_default() -> None:
    profiles = _profiles()
    custom = profiles["custom"]
    second = _second_profile()
    room_id = _create_generated_room(custom["id"])
    room_service = RoomService()
    room_service.join_room(room_id, second)
    ai_member_id = room_service.add_ai_member(room_id, custom["id"])

    view = GameService().get_session(room_id, profile_id=custom["id"])
    assert view.state["preset_character_pool"] == []
    by_profile = {
        item["profile_id"]: item for item in view.members if item["profile_id"]
    }
    by_id = {item["member_id"]: item for item in view.members}
    assert by_profile[custom["id"]]["pending_character"] is True
    assert by_profile[custom["id"]]["pending_character_label"] == "待确认角色"
    assert by_profile[second]["pending_character"] is True
    assert by_profile[second]["pending_character_label"] == "待确认角色"
    # 生成式故事的 AI 角色由角色 Agent 完整创建；房主不可见完整卡/暗线，
    # 但角色可见信息（姓名/职业/头像摘要）仍然展示。
    assert by_id[ai_member_id]["pending_character"] is False
    assert by_id[ai_member_id]["character_hidden"] is True
    assert by_id[ai_member_id]["character_name"]
    assert by_id[ai_member_id]["display_name"] == by_id[ai_member_id]["character_name"]
    assert by_id[ai_member_id]["character_occupation"]
    with db_session() as session:
        from app.domain.character_readiness import is_pending_character_sheet
        from app.infrastructure.db.models import RoomCharacter

        ai_row = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == ai_member_id,
            )
        )
        assert ai_row is not None
        assert not is_pending_character_sheet(ai_row.state_json)
        assert ai_row.state_json.get("name") == by_id[ai_member_id]["character_name"]
        assert ai_row.state_json.get("_ai_agent_generated") is True

    service = GameService()
    with pytest.raises(GameError) as exc:
        service.start(room_id, profile_id=custom["id"])
    assert exc.value.code == "CHARACTER_INCOMPLETE"
    assert "请完善角色" in exc.value.message

    # 生成式故事不允许任何入口再使用预设角色池。
    with pytest.raises(GameError) as create_exc:
        _create_generated_room(
            custom["id"], {"source": "pregen", "id": "reporter"}
        )
    assert create_exc.value.code == "PRESET_POOL_STORY_ONLY"

    generated_room = _create_generated_room(custom["id"])
    with pytest.raises(GameError) as join_pregen:
        room_service.join_room(
            generated_room, second, {"source": "pregen", "id": "reporter"}
        )
    assert join_pregen.value.code == "PRESET_POOL_STORY_ONLY"
    with pytest.raises(GameError) as ai_pregen:
        room_service.add_ai_member(
            generated_room,
            custom["id"],
            character={"source": "pregen", "id": "reporter"},
        )
    assert ai_pregen.value.code == "PRESET_POOL_STORY_ONLY"

    # 房间内选择自带角色即可补全待确认状态，随后可正常开局。
    room_service.remove_ai_member(room_id, custom["id"], ai_member_id)
    room_service.set_room_character(
        room_id, custom["id"], inline_character(name="房主调查员")
    )
    room_service.set_room_character(
        room_id, second, inline_character(name="第二调查员")
    )
    room_service.set_ready(room_id, second, True)
    started = service.start(room_id, profile_id=custom["id"])
    assert started.status == "playing"
    final_view = service.get_session(room_id, profile_id=custom["id"])
    assert all(
        not item["pending_character"]
        for item in final_view.members
        if item["role"] != "gm"
    )
