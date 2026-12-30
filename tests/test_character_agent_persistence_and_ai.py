"""角色 Agent 会话/推荐持久化、角色去重与 AI 角色管理回归。"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import select

from app.application.character_agent_service import CharacterAgentService
from app.application.character_service import CharacterService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.character_readiness import is_pending_character_sheet
from app.domain.errors import GameError
from app.infrastructure.db.models import Profile, Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from support import inline_character


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _extra_profile(slot: str = "test_agent_second", name: str = "第二名玩家") -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == slot)
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot=slot,
                family="custom",
                display_name=name,
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _generated_room(
    profile_id: int, *, play_mode: str = "roleplay", dm_mode: bool = False
) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode=play_mode,
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=dm_mode,
            visibility="public",
        )
    )


def _ai_sheet(room_id: int, member_id: int) -> dict:
    with db_session() as session:
        row = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == member_id,
            )
        )
        assert row is not None
        return dict(row.state_json or row.snapshot_json or {})


def test_story_recommendation_generated_once_and_conversation_persisted(
    monkeypatch,
) -> None:
    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    second_id = _extra_profile()
    room_id = _generated_room(host_id)
    RoomService().join_room(room_id, second_id)
    agent = CharacterAgentService()

    calls = {"count": 0}
    original = CharacterAgentService._mock_from_ctx

    def counting_mock(self, ctx):
        calls["count"] += 1
        return original(self, ctx)

    monkeypatch.setattr(CharacterAgentService, "_mock_from_ctx", counting_mock)

    first = agent.recommend_for_room(room_id, host_id)
    assert first["recommended"] is True
    assert first.get("cached") is False
    assert calls["count"] == 1
    first_name = first["sheet"]["name"]
    assert first_name

    # 关闭再打开 / 再次请求：直接复用已保存会话，不再触发角色 Agent 生成。
    second = agent.recommend_for_room(room_id, host_id)
    assert second["recommended"] is True
    assert second.get("cached") is True
    assert second["reply"] == first["reply"]
    assert second["sheet"]["name"] == first_name
    assert calls["count"] == 1

    form = CharacterService().room_character_form(room_id, host_id)
    saved_session = form["character_agent_session"]
    assert saved_session["recommendation_generated"] is True
    assert saved_session["messages"][-1]["role"] == "assistant"
    assert saved_session["messages"][-1]["content"] == first["reply"]
    assert saved_session["agent_sheet"]["name"] == first_name
    assert "character_agent_sessions" not in form

    # 正常多轮对话输出同样持久化：关闭后重新读取仍能看到完整对话和最新建议卡。
    follow_up = agent.chat(
        host_id,
        [
            {"role": "assistant", "content": first["reply"]},
            {"role": "user", "content": "我就按这个方向来，帮我完善角色。"},
        ],
        draft=first["sheet"],
        room_id=room_id,
    )
    refreshed = CharacterService().room_character_form(room_id, host_id)
    session_after = refreshed["character_agent_session"]
    assert [item["role"] for item in session_after["messages"]] == [
        "assistant",
        "user",
        "assistant",
    ]
    assert session_after["messages"][-1]["content"] == follow_up["reply"]
    assert session_after["agent_sheet"]["name"] == follow_up["sheet"]["name"]
    assert session_after["recommendation_generated"] is True

    # 不同玩家之间的推荐角色不重复：第二个玩家的表单能看到并避开已有推荐名。
    second_form = CharacterService().room_character_form(room_id, second_id)
    assert first_name in {
        item["name"] for item in second_form["existing_characters"]
    }
    second_recommendation = agent.recommend_for_room(room_id, second_id)
    assert second_recommendation["sheet"]["name"] != first_name


def test_generated_ai_character_is_complete_hidden_and_regeneratable() -> None:
    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id)
    service = RoomService()
    service.set_room_character(
        room_id, host_id, inline_character(name="房主调查员")
    )
    first_ai = service.add_ai_member(room_id, host_id)
    second_ai = service.add_ai_member(room_id, host_id)

    first_sheet = _ai_sheet(room_id, first_ai)
    second_sheet = _ai_sheet(room_id, second_ai)
    for sheet in (first_sheet, second_sheet):
        assert not is_pending_character_sheet(sheet)
        assert sheet.get("_ai_agent_generated") is True
        assert sheet.get("name")
        assert sheet.get("occupation")
        assert sheet.get("secret_line")
        assert sheet.get("story") or sheet.get("background")
    assert first_sheet["name"] != second_sheet["name"]
    assert "房主调查员" not in {first_sheet["name"], second_sheet["name"]}

    view = GameService().get_session(room_id, profile_id=host_id)
    by_id = {item["member_id"]: item for item in view.members}
    for member_id in (first_ai, second_ai):
        member = by_id[member_id]
        assert member["is_ai"] is True
        assert member["character_hidden"] is True
        assert member["character_name"]
        assert member["display_name"] == member["character_name"]
        assert member["character_occupation"]
        assert member["character_summary"]
        assert member["pending_character"] is False
        assert member["character_preset"] is False
        assert member["character_regeneratable"] is True

    # 房主不能手动调整 AI 玩家角色，只能重新生成。
    with pytest.raises(GameError) as exc:
        service.update_ai_member_character(
            room_id,
            host_id,
            first_ai,
            {"source": "inline", "sheet": first_sheet},
        )
    assert exc.value.code == "AI_CHARACTER_MANAGED"

    old_name = first_sheet["name"]
    service.regenerate_ai_member_character(room_id, host_id, first_ai)
    regenerated = _ai_sheet(room_id, first_ai)
    assert regenerated["name"] != old_name
    assert regenerated["name"] not in {second_sheet["name"], "房主调查员"}
    assert not is_pending_character_sheet(regenerated)
    assert _ai_sheet(room_id, second_ai)["name"] == second_sheet["name"]
    after = GameService().get_session(room_id, profile_id=host_id)
    after_member = next(
        item for item in after.members if item["member_id"] == first_ai
    )
    assert after_member["character_hidden"] is True
    assert after_member["character_name"] == regenerated["name"]

    # AI 角色已完成，玩家角色也完成后可以正常开局。
    second_id = _extra_profile(slot="test_ai_start_second")
    service.join_room(room_id, second_id)
    service.set_room_character(
        room_id, second_id, inline_character(name="第二调查员")
    )
    service.set_ready(room_id, second_id, True)
    started = GameService().start(room_id, profile_id=host_id)
    assert started.status == "playing"


def test_generated_dm_host_sees_full_character_and_must_approve_ai() -> None:
    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id, dm_mode=True)
    service = RoomService()
    second_id = _extra_profile(slot="test_dm_human_player")
    service.join_room(room_id, second_id)
    service.set_room_character(
        room_id,
        second_id,
        inline_character(
            name="人类调查员",
            updates={"secret_line": "人类角色的隐藏秘密"},
        ),
    )
    member_id = service.add_ai_member(room_id, host_id)
    sheet = _ai_sheet(room_id, member_id)
    assert not is_pending_character_sheet(sheet)

    view = GameService().get_session(room_id, profile_id=host_id)
    member = next(item for item in view.members if item["member_id"] == member_id)
    # 人类 KP 模式下 AI 玩家必须先审批，不能直接准备；但角色信息对 KP 可见。
    assert member["is_ai"] is True
    assert member["character_hidden"] is False
    assert member["ready"] is False
    assert member["approval_status"] == "pending"
    assert member["character_name"] == sheet["name"]
    assert member["character_occupation"]
    assert member["character_summary"]

    full_card = GameService().get_member_character(room_id, host_id, member_id)
    assert full_card.get("public_only") is not True
    assert full_card["character_hidden"] is False
    assert full_card["sheet"]["name"] == sheet["name"]
    assert full_card["sheet"]["secret_line"] == sheet["secret_line"]
    assert full_card["sheet"]["attributes"] == sheet["attributes"]
    assert "skills" in full_card["sheet"]
    assert full_card["sheet"]["theme_color"] == sheet["theme_color"]
    assert full_card["sheet"]["avatar"] == sheet["avatar"]

    # 人类扮演角色的完整角色卡（含隐藏暗线与人物关系）同样对 KP 可见。
    human_member = next(item for item in view.members if item["profile_id"] == second_id)
    human_card = GameService().get_member_character(
        room_id, host_id, human_member["member_id"]
    )
    assert human_card["character_hidden"] is False
    assert human_card["sheet"]["secret_line"] == "人类角色的隐藏秘密"
    assert human_card["sheet"]["important_person"]

    approved = GameService().decide_member_character(
        room_id, host_id, member_id, approve=True
    )
    approved_member = next(
        item for item in approved.members if item["member_id"] == member_id
    )
    assert approved_member["approval_status"] == "approved"
    assert approved_member["ready"] is True

    # 重新生成角色后需要人类 KP 重新批准。
    old_name = sheet["name"]
    service.regenerate_ai_member_character(room_id, host_id, member_id)
    regenerated = _ai_sheet(room_id, member_id)
    assert regenerated["name"] != old_name
    after_regenerate = GameService().get_session(room_id, profile_id=host_id)
    regenerated_member = next(
        item for item in after_regenerate.members if item["member_id"] == member_id
    )
    assert regenerated_member["approval_status"] == "pending"
    assert regenerated_member["ready"] is False
    assert regenerated_member["character_hidden"] is False
    regenerated_card = GameService().get_member_character(
        room_id, host_id, member_id
    )
    assert regenerated_card["sheet"]["secret_line"] == regenerated["secret_line"]

    rejected = GameService().decide_member_character(
        room_id, host_id, member_id, approve=False
    )
    rejected_member = next(
        item for item in rejected.members if item["member_id"] == member_id
    )
    assert rejected_member["approval_status"] == "rejected"
    assert rejected_member["ready"] is False


def test_ai_kp_generated_ai_is_auto_ready_without_approval() -> None:
    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id, dm_mode=False)
    service = RoomService()
    member_id = service.add_ai_member(room_id, host_id)
    view = GameService().get_session(room_id, profile_id=host_id)
    member = next(item for item in view.members if item["member_id"] == member_id)
    assert member["is_ai"] is True
    assert member["approval_status"] == "approved"
    assert member["ready"] is True
    # AI-KP 模式延续原有隐藏完整卡、仅展示公开可见信息的边界。
    assert member["character_hidden"] is True


def test_generated_investigation_ai_is_complete_and_hidden() -> None:
    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id, play_mode="investigation")
    member_id = RoomService().add_ai_member(room_id, host_id)
    sheet = _ai_sheet(room_id, member_id)
    assert not is_pending_character_sheet(sheet)
    assert sheet.get("_ai_agent_generated") is True
    assert sheet.get("name")
    view = GameService().get_session(room_id, profile_id=host_id)
    member = next(item for item in view.members if item["member_id"] == member_id)
    assert member["character_hidden"] is True
    assert member["character_name"] == sheet["name"]
    assert member["character_occupation"]


def test_character_agent_room_api_persists_recommendation_and_ai_routes(
    client,
) -> None:
    profiles = {
        item["slot"]: item
        for item in client.get("/api/v1/me/profiles").json()["items"]
    }
    profile = profiles["custom"]
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "play_mode": "roleplay",
            "tags": ["ocean", "investigation", "dark"],
            "difficulty": "standard",
            "time_target_min": 30,
            "adventure": "旧码头连续有人失踪，调查者必须查清真相",
        },
    ).json()
    room_id = created["session_id"]

    first = client.post(
        f"/api/v1/rooms/{room_id}/character-recommendation",
        json={"profile_id": profile["id"]},
    )
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["recommended"] is True
    assert first_data.get("cached") is False
    second = client.post(
        f"/api/v1/rooms/{room_id}/character-recommendation",
        json={"profile_id": profile["id"]},
    )
    assert second.status_code == 200
    second_data = second.json()
    assert second_data.get("cached") is True
    assert second_data["reply"] == first_data["reply"]
    assert second_data["sheet"]["name"] == first_data["sheet"]["name"]

    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile["id"]},
    ).json()
    session = form["character_agent_session"]
    assert session["recommendation_generated"] is True
    assert session["messages"][-1]["content"] == first_data["reply"]

    chatted = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [
                {"role": "assistant", "content": first_data["reply"]},
                {"role": "user", "content": "就按推荐方向来。"},
            ],
            "draft": first_data["sheet"],
            "room_id": room_id,
        },
    )
    assert chatted.status_code == 200
    follow_reply = chatted.json()["reply"]
    refreshed = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile["id"]},
    ).json()
    assert refreshed["character_agent_session"]["messages"][-1]["content"] == follow_reply

    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={"profile_id": profile["id"]},
    )
    assert added.status_code == 200, added.text
    ai_member = next(m for m in added.json()["members"] if m["is_ai"])
    assert ai_member["character_hidden"] is True
    assert ai_member["character_name"]
    assert ai_member["character_occupation"]
    assert ai_member["pending_character"] is False

    blocked = client.put(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_member['member_id']}/character",
        json={
            "profile_id": profile["id"],
            "character": {"source": "pregen", "id": "reporter"},
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "AI_CHARACTER_MANAGED"
    regenerated = client.post(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_member['member_id']}/regenerate",
        json={"profile_id": profile["id"]},
    )
    assert regenerated.status_code == 200, regenerated.text
    ai_after = next(m for m in regenerated.json()["members"] if m["is_ai"])
    assert ai_after["character_hidden"] is True
    assert ai_after["pending_character"] is False


def test_frontends_support_session_restore_and_ai_regenerate() -> None:
    from pathlib import Path

    legacy = Path("app/static/app.js").read_text(encoding="utf-8")
    react = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    lobby_api = Path("web/src/api/lobby.ts").read_text(encoding="utf-8")
    assert "character_agent_session" in legacy
    assert "hasSavedMessages" in legacy
    assert "regenerateAiMember" in legacy
    assert "重新生成角色" in legacy
    assert "character_summary" in legacy
    assert "character_occupation" in react
    assert "character_regeneratable" in legacy
    assert "character_regeneratable" in react
    assert "character_preset" in legacy
    assert "character_preset" in react
    assert "重新生成角色" in react
    assert "/regenerate" in lobby_api
    assert "cursor-waiting" in Path("app/static/style.css").read_text(encoding="utf-8")
    assert "cursor-waiting" in Path("web/src/styles.css").read_text(encoding="utf-8")
    assert "添加中…" in legacy or "setWaitingCursor" in legacy
    assert "添加中…" in react


def test_character_agent_normalizes_list_skills_from_model_output() -> None:
    merged = CharacterAgentService._merge_sheet(
        {"skills": {}, "skill_labels": {}},
        {
            "skills": [
                {"name": "潮汐与水文辨识", "value": 65},
                {"name": "日志与档案比对", "value": 60},
            ],
            "skill_labels": ["潮汐与水文辨识", "日志与档案比对"],
        },
    )
    assert merged["skills"] == {"潮汐与水文辨识": 65, "日志与档案比对": 60}
    assert merged["skill_labels"]["潮汐与水文辨识"] == "潮汐与水文辨识"


def test_character_agent_generates_avatar_and_random_theme_color() -> None:
    import base64
    import re

    from app.domain.character_theme import THEME_COLOR_PALETTE

    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id)
    result = CharacterAgentService().recommend_for_room(room_id, host_id)
    sheet = result["sheet"]
    theme_color = str(sheet.get("theme_color") or "")
    assert theme_color in THEME_COLOR_PALETTE
    avatar = str(sheet.get("avatar") or "")
    assert avatar.startswith("data:image/svg+xml;base64,")
    svg = base64.b64decode(avatar.split(",", 1)[1]).decode("utf-8")
    assert theme_color in svg
    assert re.search(r"#?[0-9a-fA-F]{6}", theme_color)

    # AI 玩家角色由角色 Agent 创建时同样自动生成头像与主题色，并在视图公开。
    RoomService().set_room_character(
        room_id, host_id, inline_character(name="房主调查员")
    )
    ai_member = RoomService().add_ai_member(room_id, host_id)
    ai_sheet = _ai_sheet(room_id, ai_member)
    ai_color = str(ai_sheet.get("theme_color") or "")
    assert ai_color in THEME_COLOR_PALETTE
    assert str(ai_sheet.get("avatar") or "").startswith(
        "data:image/svg+xml;base64,"
    )
    view = GameService().get_session(room_id, profile_id=host_id)
    by_id = {item["member_id"]: item for item in view.members}
    assert by_id[ai_member]["character_theme_color"] == ai_color
    host_member = next(
        item for item in view.members if item["profile_id"] == host_id
    )
    assert host_member["character_theme_color"]
    assert by_id[ai_member]["character_avatar"] == ai_sheet["avatar"]


def test_theme_color_helper_is_valid_and_preserves_existing() -> None:
    from app.domain.character_theme import (
        THEME_COLOR_PALETTE,
        ensure_theme_color,
        random_theme_color,
    )

    sheet: dict = {}
    color = ensure_theme_color(sheet)
    assert color in THEME_COLOR_PALETTE
    assert sheet["theme_color"] == color
    assert ensure_theme_color(sheet) == color
    other = random_theme_color(exclude=[item for item in THEME_COLOR_PALETTE if item != color])
    assert other == color


def test_character_theme_colors_do_not_repeat_in_room_or_library() -> None:
    from app.application.character_service import CharacterService
    from app.domain.character_theme import is_valid_theme_color

    profiles = _profiles()
    host_id = profiles["custom"]["id"]
    room_id = _generated_room(host_id)
    service = RoomService()
    service.set_room_character(
        room_id, host_id, inline_character(name="独色房主")
    )
    ai_ids = [service.add_ai_member(room_id, host_id) for _ in range(3)]
    view = GameService().get_session(room_id, profile_id=host_id)
    colors = [
        item["character_theme_color"]
        for item in view.members
        if item["role"] != "gm" and not item["pending_character"]
    ]
    assert len(colors) == 4
    assert all(is_valid_theme_color(color) for color in colors)
    assert len({color.lower() for color in colors}) == len(colors)
    for member_id in ai_ids:
        sheet = _ai_sheet(room_id, member_id)
        assert sheet["theme_color"] in colors

    # 角色库中新角色也避免与同档案已有角色重复使用主题色。
    creator = CharacterService()
    base = inline_character()["sheet"]
    created_colors = []
    for index in range(3):
        sheet = copy.deepcopy(base)
        sheet["name"] = f"主题色测试{index}"
        saved = creator.create_character(host_id, sheet["name"], sheet)
        created_colors.append(saved["theme_color"])
    assert len(set(created_colors)) == 3


def test_legacy_ai_loading_state_survives_polling_rerender() -> None:
    from pathlib import Path

    legacy = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "state.aiAdding = true" in legacy
    assert "state.aiAdding = false" in legacy
    assert "state.aiRegeneratingMemberId = memberId" in legacy
    assert "state.aiRegeneratingMemberId = null" in legacy
    assert 'regenerate.textContent = regenerating ? "生成中…" : "重新生成角色"' in legacy
    assert "el.addAiBtn.textContent = aiAdding" in legacy
