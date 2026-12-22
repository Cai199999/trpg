"""准备阶段故事梗概消息与饰演模式故事角色推荐回归。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.application.character_agent_service import CharacterAgentService
from app.application.character_service import CharacterService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.mode_labels import master_label_for_ruleset
from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from support import inline_character


def _custom_profile_id() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "test_prep_brief"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test_prep_brief",
                family="custom",
                display_name="筹备角色玩家",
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


def _chat_messages(view) -> list:
    return [message for message in view.messages if message.kind == "chat"]


def test_ai_host_prep_chat_outputs_story_synopsis() -> None:
    profile_id = _custom_profile_id()
    room_id = _generated_room(profile_id, dm_mode=False)
    view = GameService().get_session(room_id, profile_id=profile_id)
    chats = _chat_messages(view)
    assert chats, "准备阶段聊天区应出现故事主持的梗概消息"
    message = chats[0]
    label = master_label_for_ruleset("custom_d100")
    assert message.role == f"{label}（AI）"
    assert message.payload.get("from") == "host_agent"
    assert message.payload.get("phase") == "prep_synopsis"
    assert "梗概：" in message.text
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.state_json.get("prep_synopsis_sent") is True
        assert room.run_sheet_json["premise"] in message.text
        assert "gm_truth" not in message.text

    # 开始后准备阶段梗概不再进入对局消息流（仍留在事件日志）。
    RoomService().set_room_character(
        room_id, profile_id, inline_character(name="筹备调查员")
    )
    service = GameService()
    service.start(room_id, profile_id=profile_id)
    playing = service.get_session(room_id, profile_id=profile_id)
    assert not any(
        (item.payload or {}).get("phase") == "prep_synopsis"
        for item in playing.messages
    )


def test_human_kp_publish_outputs_edited_synopsis_to_prep_chat() -> None:
    profile_id = _custom_profile_id()
    room_id = _generated_room(profile_id, dm_mode=True)
    service = GameService()
    world = service.publish_gm_room(
        room_id,
        profile_id,
        {
            "title": "确认后的标题",
            "synopsis": "主持人确认后的故事梗概：潮水退去后灯塔下露出旧船骸。",
            "notes": ["强调旧码头失踪案"],
        },
    )
    chats = _chat_messages(world)
    assert chats
    message = chats[-1]
    assert message.payload.get("from") == "host_agent"
    assert message.payload.get("phase") == "prep_synopsis"
    assert "主持人确认后的故事梗概" in message.text
    assert "旧码头失踪案" not in message.text


def test_roleplay_story_character_context_available_for_generated_room_only() -> None:
    profile_id = _custom_profile_id()
    roleplay_room = _generated_room(profile_id, play_mode="roleplay")
    investigation_room = _generated_room(profile_id, play_mode="investigation")

    service = CharacterService()
    roleplay_form = service.room_character_form(roleplay_room, profile_id)
    context = roleplay_form["story_context"]
    assert context is not None
    assert context["title"]
    assert context["premise"]
    assert context["protagonist"]["occupation"]
    assert context["recommended_roles"]
    assert context["recommended_roles"][0]["title"]
    assert "推荐方向" in context["opening_message"]
    serialized = json.dumps(context, ensure_ascii=False)
    assert "gm_truth" not in serialized
    assert "truth_ref" not in serialized
    assert "hidden_identity" not in serialized

    investigation_form = service.room_character_form(
        investigation_room, profile_id
    )
    assert investigation_form["story_context"] is None

    # 预设故事使用预设角色池，不走故事生成角色推荐。
    coc_profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "coc"
    )
    preset_room = RoomService().create_room(
        RoomCreateSpec(
            profile_id=coc_profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
        )
    )
    preset_form = service.room_character_form(preset_room, coc_profile["id"])
    assert preset_form["story_context"] is None


def test_character_agent_prompt_and_endpoint_recommend_story_roles(
    client: TestClient,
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
            "adventure": "潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
        },
    ).json()
    room_id = created["session_id"]
    form = client.get(
        f"/api/v1/rooms/{room_id}/character-form",
        params={"profile_id": profile["id"]},
    ).json()
    context = form["story_context"]
    assert context and context["recommended_roles"]

    prompt = CharacterAgentService()._build_system_prompt(
        form["mode"], form["base_sheet"], form
    )
    assert "本局故事角色资料" in prompt
    assert context["recommended_roles"][0]["title"] in prompt

    recommended = client.post(
        f"/api/v1/rooms/{room_id}/character-recommendation",
        json={"profile_id": profile["id"]},
    )
    assert recommended.status_code == 200
    payload = recommended.json()
    assert payload["recommended"] is True
    assert payload["story_context"]["recommended_roles"]
    assert "推荐方向" in payload["reply"]
    assert payload["sheet"]["name"]
    role_title = payload["story_context"]["recommended_roles"][0]["title"]
    assert payload["sheet"]["occupation"] == role_title


def test_frontends_load_room_story_recommendation() -> None:
    from pathlib import Path

    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "character-recommendation" in legacy_js
    assert "loadRoomCharacterRecommendation" in legacy_js
    assert "story_context" in legacy_js


def test_investigation_premise_and_prep_synopsis_do_not_leak_internal_guidance() -> None:
    from app.domain.play_mode import STORY_GENERATION_GUIDANCE
    from app.domain.story_briefing import prep_synopsis_text

    profile_id = _custom_profile_id()
    room_id = _generated_room(profile_id, play_mode="investigation")
    view = GameService().get_session(room_id, profile_id=profile_id)
    chats = _chat_messages(view)
    assert chats
    text = chats[0].text
    guidance = STORY_GENERATION_GUIDANCE["investigation"]
    assert "本局为调查模式" not in text
    assert "不要假设固定玩家角色" not in text
    assert guidance not in text
    with db_session() as session:
        room = session.get(Room, room_id)
        assert guidance not in str(room.run_sheet_json.get("premise") or "")

    # 历史房间的 premise 若已混入生成指令，展示前也会剔除。
    polluted = prep_synopsis_text(
        {"title": "旧房间", "premise": f"公开梗概。{guidance}"},
        {},
    )
    assert "公开梗概" in polluted
    assert guidance not in polluted


def test_prep_stage_chat_target_supports_kp_agent_in_frontends() -> None:
    from pathlib import Path

    legacy_html = Path("app/static/index.html").read_text(encoding="utf-8")
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    react_room = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    assert 'id="waiting-chat-target"' in legacy_html
    assert "syncWaitingChatTarget" in legacy_js
    assert "/kp-chat" in legacy_js
    assert "allowKp" in react_room
    assert "sendKpOocChat" in react_room
    assert "（AI）" in react_room
