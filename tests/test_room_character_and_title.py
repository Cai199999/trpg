"""待添加角色占位、开局角色完整性校验与异步标题 Agent。"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

import pytest
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.application.title_agent_service import (
    TITLE_PLACEHOLDER,
    TitleAgentService,
    build_story_outline,
    clean_title,
)
from app.domain.character_readiness import (
    PENDING_CHARACTER_FLAG,
    is_pending_character_sheet,
)
from app.domain.errors import GameError
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Profile, Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _inline_reporters() -> dict:
    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse", "1.0.0").pregen("reporter").sheet
    )
    return {"source": "inline", "sheet": sheet}


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "test_title")
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test_title",
                family="coc",
                display_name="未创建角色玩家",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def test_ai_member_uses_available_pregen_then_placeholder() -> None:
    profiles = _profiles()
    coc = profiles["coc"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=coc["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    # 房间里已有 host 的 reporter（艾琳·布莱克）；AI 应依次拿到剩余预设。
    first_ai = RoomService().add_ai_member(room_id, coc["id"])
    second_ai = RoomService().add_ai_member(room_id, coc["id"])
    third_ai = RoomService().add_ai_member(room_id, coc["id"])
    service = GameService()
    view = service.get_session(room_id, profile_id=coc["id"])
    by_id = {item["member_id"]: item for item in view.members}
    assert by_id[first_ai]["character_name"] == "知情记者"
    assert by_id[first_ai]["pending_character"] is False
    assert by_id[second_ai]["character_name"] == "托马斯·格雷"
    assert by_id[second_ai]["pending_character"] is False
    assert by_id[third_ai]["pending_character"] is True
    assert by_id[third_ai]["character_name"] == ""
    assert by_id[third_ai]["pending_character_label"] == "待确认角色"
    with db_session() as session:
        rc = session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == third_ai,
            )
        )
        assert rc is not None
        assert rc.state_json.get(PENDING_CHARACTER_FLAG) is True
        assert is_pending_character_sheet(rc.state_json)
        room = session.get(Room, room_id)
        tokens = [
            t
            for t in (session.scalar(
                select(__import__("app.infrastructure.db.models", fromlist=["Scene"]).Scene)
                .where(__import__("app.infrastructure.db.models", fromlist=["Scene"]).Scene.room_id == room_id)
            ).scene_json.get("tokens") or [])
            if t.get("id") == f"player_{third_ai}"
        ]
        assert tokens and tokens[0]["name"] == "待确认角色"

    # 仍有待添加 AI 角色时拒绝开局并给出请完善角色提示。
    with pytest.raises(GameError) as exc_info:
        service.start(room_id, profile_id=coc["id"])
    assert exc_info.value.code == "CHARACTER_INCOMPLETE"
    assert "请完善角色" in exc_info.value.message
    assert f"AI 同伴 {by_id[third_ai]['seat_no']}" in exc_info.value.message

    # 房主不能手动调整 AI 角色；移除占用 doctor 的 AI 后，通过“重新生成”
    # 让待添加 AI 从房间预设池获得可用角色，随后允许开局。
    RoomService().remove_ai_member(room_id, coc["id"], second_ai)
    with pytest.raises(GameError) as managed:
        RoomService().update_ai_member_character(
            room_id,
            coc["id"],
            third_ai,
            {"source": "pregen", "id": "doctor"},
        )
    assert managed.value.code == "AI_CHARACTER_MANAGED"
    RoomService().regenerate_ai_member_character(room_id, coc["id"], third_ai)
    view = service.get_session(room_id, profile_id=coc["id"])
    fixed = next(item for item in view.members if item["member_id"] == third_ai)
    assert fixed["pending_character"] is False
    assert fixed["character_name"] == "托马斯·格雷"
    assert fixed["character_preset"] is True
    assert fixed["character_regeneratable"] is False
    started = service.start(room_id, profile_id=coc["id"])
    assert started.status == "playing"


def test_start_rejects_human_player_without_character() -> None:
    profiles = _profiles()
    custom = profiles["custom"]
    p2 = _second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            story_source="preset",
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(room_id, p2)
    service = GameService()
    view = service.get_session(room_id, profile_id=custom["id"])
    player = next(item for item in view.members if item["profile_id"] == p2)
    assert player["pending_character"] is True
    with pytest.raises(GameError) as exc_info:
        service.start(room_id, profile_id=custom["id"])
    assert exc_info.value.code == "CHARACTER_INCOMPLETE"
    assert "请完善角色" in exc_info.value.message
    assert "未创建角色玩家" in exc_info.value.message


def test_title_agent_rules_and_validation() -> None:
    assert clean_title("《雾港钟声》") == "雾港钟声"
    with pytest.raises(Exception):
        clean_title("第3夜")
    outline = build_story_outline(
        {
            "premise": "雨夜港口失踪案",
            "opening": "雨落在旧码头。",
            "beats": ["抵达", "钟声", "真相"],
            "npcs": [{"name": "守塔人", "role": "知情者"}],
            "tags": ["ocean", "dark"],
            "tag_labels": {"ocean": "海洋", "dark": "黑暗"},
            "gm_truth": "隐藏真相不应进入大纲",
        },
        {"adventure_prompt": "查清旧码头失踪案"},
    )
    assert outline["premise"] == "雨夜港口失踪案"
    assert "gm_truth" not in json.dumps(outline, ensure_ascii=False)
    result = TitleAgentService.generate_title(
        outline,
        call_model=lambda _: '{"title":"《退潮钟》"}',
    )
    assert result["title"] == "退潮钟"
    calls = {"n": 0}

    def flaky(_):
        calls["n"] += 1
        if calls["n"] == 1:
            return "第2夜"
        return '{"title":"潮汐盲区"}'

    retried = TitleAgentService.generate_title(outline, call_model=flaky)
    assert retried["title"] == "潮汐盲区"
    assert calls["n"] == 2


def test_blank_title_schedules_async_title_agent_and_keeps_user_title(monkeypatch) -> None:
    from app.config import settings

    profiles = _profiles()
    custom = profiles["custom"]
    TitleAgentService.clear()
    # 跳过同步 draft 的 HTTP 调用，只验证标题 Agent 的异步调度。
    monkeypatch.setattr(
        StoryGeneratorService,
        "_draft_with_llm",
        lambda self, **kwargs: {
            "title": "草稿标题",
            "premise": "雨夜港口失踪案",
            "opening": "雨落在旧码头，钟声从雾里传来。",
            "beats": ["抵达码头", "寻找守塔人", "揭开潮钟"],
        },
    )
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "title_agent_llm_enabled", True)
    gate = threading.Event()

    def fake_title_call(outline):
        gate.wait(timeout=5)
        return '{"title":"雾港钟声"}'

    monkeypatch.setattr(
        TitleAgentService, "_default_call", staticmethod(fake_title_call)
    )
    try:
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=custom["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                tags=["ocean", "investigation", "dark"],
                difficulty="standard",
                time_target_min=30,
                adventure="雨夜旧码头失踪案",
                character=_inline_reporters(),
            )
        )
        from app.infrastructure.db.models import Event

        with db_session() as session:
            room = session.get(Room, room_id)
            # 故事 Agent 不生成标题：初始为占位标题，由独立命名 Agent 后台完成。
            assert room.title == TITLE_PLACEHOLDER
            assert room.run_sheet_json["title"] == TITLE_PLACEHOLDER
            assert room.state_json["title_status"] == "pending"
            assert room.state_json["title_source"] == "title_agent"
            synopsis_event = session.scalar(
                select(Event).where(
                    Event.room_id == room_id,
                    Event.type == "room.chat",
                )
            )
            synopsis_text = (synopsis_event.payload_json or {}).get("text", "")
            assert "梗概：" in synopsis_text
            assert "草稿标题" not in synopsis_text
        gate.set()
        from app.application.agent_job_service import AgentJobWorker

        assert AgentJobWorker().run_once() is True
        done = TitleAgentService.wait(room_id, timeout=5)
        assert done is not None and done["status"] == "done"
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room.title == "雾港钟声"
            assert room.state_json["title_status"] == "generated"
            assert room.state_json["title_source"] == "title_agent"
            assert room.run_sheet_json["title"] == "雾港钟声"
            synopsis_event = session.scalar(
                select(Event).where(
                    Event.room_id == room_id,
                    Event.type == "room.chat",
                )
            )
            synopsis_text = (synopsis_event.payload_json or {}).get("text", "")
            assert "《雾港钟声》" in synopsis_text
            assert "草稿标题" not in synopsis_text

        # 开局 finalize 不覆盖标题 Agent 的标题。
        monkeypatch.setattr(settings, "llm_provider", "mock")
        service = GameService()
        service.start(room_id, profile_id=custom["id"])
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room.title == "雾港钟声"
            assert room.state_json["title_source"] == "title_agent"

        # 用户填写标题时不调度命名 Agent。
        user_room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=custom["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                title="我的自定义标题",
                tags=["ocean", "investigation", "dark"],
                difficulty="standard",
                time_target_min=30,
                character=_inline_reporters(),
            )
        )
        with db_session() as session:
            user_room = session.get(Room, user_room_id)
            assert user_room.title == "我的自定义标题"
            assert user_room.state_json["title_status"] == "fixed"
            assert user_room.state_json["title_source"] == "user"
            assert user_room.run_sheet_json["title"] == "我的自定义标题"
            synopsis_event = session.scalar(
                select(Event).where(
                    Event.room_id == user_room_id,
                    Event.type == "room.chat",
                )
            )
            assert "《我的自定义标题》" in (
                synopsis_event.payload_json or {}
            ).get("text", "")
            assert "草稿标题" not in (
                synopsis_event.payload_json or {}
            ).get("text", "")
        assert TitleAgentService.status(user_room_id)["status"] == "none"
    finally:
        gate.set()
        TitleAgentService.clear()


def test_frontends_show_pending_character_and_pending_title() -> None:
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    react_room = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    assert "待确认角色" in legacy_js
    assert "pending_character" in legacy_js
    assert "生成标题中" in legacy_js
    assert "pending_character_label" in react_room
    assert "待完善角色" in react_room
    assert "生成标题中" in react_room


def test_ready_rejected_until_character_complete_and_enters_unready() -> None:
    profiles = _profiles()
    custom = profiles["custom"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="旧码头失踪案",
        )
    )
    view = GameService().get_session(room_id, profile_id=custom["id"])
    host = next(
        item for item in view.members if item["profile_id"] == custom["id"]
    )
    assert host["ready"] is False
    assert host["pending_character"] is True
    with pytest.raises(GameError) as exc:
        RoomService().set_ready(room_id, custom["id"], True)
    assert exc.value.code == "CHARACTER_INCOMPLETE"
    assert "请先完善角色" in exc.value.message

    RoomService().set_room_character(
        room_id, custom["id"], _inline_reporters()
    )
    result = RoomService().set_ready(room_id, custom["id"], True)
    assert result["ready"] is True
    view_after = GameService().get_session(room_id, profile_id=custom["id"])
    assert next(
        item for item in view_after.members
        if item["profile_id"] == custom["id"]
    )["ready"] is True
