"""调查/饰演玩法模式、KP 注入优先级与筹备候选角色回归。"""

from __future__ import annotations

from pathlib import Path
import copy

from sqlalchemy import select

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.prep_character_service import PrepCharacterService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_prep_service import StoryPrepService
from app.domain.errors import GameError
from app.domain.play_mode import (
    is_preset_character,
    mode_default_injection,
    normalize_play_mode,
    room_play_mode,
)
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    Character,
    Profile,
    Room,
    RoomCharacter,
    RoomMember,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _second_profile() -> int:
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
            )
            session.add(profile)
            session.flush()
        return profile.id


def _third_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "test3")
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test3",
                family="custom",
                display_name="玩家三",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _make_character(profile_id: int, *, name: str) -> int:
    sheet = copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .pregen("william_harper")
        .sheet
    )
    sheet["name"] = name
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        character = Character(
            owner_id=user.id,
            profile_id=profile_id,
            ruleset_id="coc7e",
            ruleset_version="1.0",
            schema_version="1.0",
            content_pack_id="core_coc7e",
            content_pack_version="1.0.0",
            name=name,
            sheet_json=sheet,
            origin="lobby",
            tags_json=[],
            status="active",
            version=1,
        )
        session.add(character)
        session.flush()
        return character.id


def _inline_spec(pack_id: str, pregen_id: str, *, name: str | None = None) -> dict:
    sheet = copy.deepcopy(
        ContentPackLoader().get(pack_id, "1.0.0").pregen(pregen_id).sheet
    )
    if name:
        sheet["name"] = name
    return {"source": "inline", "sheet": sheet}


def _create_generated_room(
    profile_id: int,
    *,
    play_mode: str = "roleplay",
    character: dict | None = None,
    dm_mode: bool = False,
    ruleset_id: str = "custom_d100",
    content_pack_id: str = "custom_lighthouse",
    tags: list[str] | None = None,
) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id=ruleset_id,
            content_pack_id=content_pack_id,
            story_source="generated",
            play_mode=play_mode,
            tags=tags if tags is not None else ["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=dm_mode,
            visibility="public",
            character=character,
        )
    )


def _create_dm_room(play_mode: str = "roleplay") -> tuple[int, int, int, int]:
    profiles = _profiles()
    gm = profiles["custom"]
    p1 = _second_profile()
    p2 = _third_profile()
    room_id = _create_generated_room(gm["id"], play_mode=play_mode, dm_mode=True)
    return room_id, gm["id"], p1, p2


def _member_character(room_id: int, profile_id: int) -> RoomCharacter:
    service = GameService()
    with db_session() as session:
        member = service.repo.get_member_by_profile(session, room_id, profile_id)
        return service.repo.get_room_character_for_member(
            session, room_id, member.id
        )


def test_play_mode_defaults_and_legacy_compat() -> None:
    profiles = _profiles()
    coc = profiles["coc"]
    char_id = _make_character(coc["id"], name="调查员甲")
    room_id = _create_generated_room(
        coc["id"],
        play_mode="investigation",
        character={"source": "library", "character_id": char_id},
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        tags=[],
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.state_json["play_mode"] == "investigation"
        assert room_run_injection(room_id) == "none"
        # 旧房间缺少 play_mode 时按饰演兼容。
        legacy = Room(state_json={}, run_sheet_json={}, ruleset_id="coc7e")
        assert room_play_mode(legacy) == "roleplay"
    assert normalize_play_mode(None) == "roleplay"
    assert normalize_play_mode("unknown") == "roleplay"
    assert mode_default_injection("investigation", False) == "none"
    assert mode_default_injection("investigation", True) == "none"
    assert mode_default_injection("roleplay", False) == "story_agent"
    assert mode_default_injection("roleplay", True) == "kp"


def room_run_injection(room_id: int) -> str:
    with db_session() as session:
        row = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert row is not None
        return str(row.story_injection)


def test_investigation_generation_decouples_player_character() -> None:
    profiles = _profiles()
    coc = profiles["coc"]
    char_id = _make_character(coc["id"], name="角色名")
    inv_room = _create_generated_room(
        coc["id"],
        play_mode="investigation",
        character={"source": "library", "character_id": char_id},
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        tags=[],
    )
    rp_room = _create_generated_room(
        coc["id"],
        play_mode="roleplay",
        character={"source": "library", "character_id": char_id},
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        tags=[],
    )
    with db_session() as session:
        inv = session.get(Room, inv_room)
        rp = session.get(Room, rp_room)
        inv_text = f"{inv.run_sheet_json.get('premise', '')} {inv.run_sheet_json.get('opening', '')}"
        rp_text = f"{rp.run_sheet_json.get('premise', '')} {rp.run_sheet_json.get('opening', '')}"
        assert "角色名" not in inv_text
        assert "角色名" in rp_text
        assert inv.state_json["play_mode"] == "investigation"
        assert rp.state_json["play_mode"] == "roleplay"
    assert room_run_injection(inv_room) == "none"
    assert room_run_injection(rp_room) == "story_agent"


def test_kp_injection_override_and_permissions() -> None:
    room_id, gm_id, p1, _p2 = _create_dm_room(play_mode="investigation")
    RoomService().join_room(room_id, p1, _inline_spec("custom_lighthouse", "reporter"))
    RoomService().set_room_character(
        room_id, p1, _inline_spec("custom_lighthouse", "reporter")
    )
    assert _member_character(room_id, p1).story_injection == "none"

    # 普通玩家不能修改注入策略。
    try:
        RoomService().set_story_injection(room_id, p1, "kp")
        assert False, "player should not modify injection"
    except GameError as exc:
        assert exc.code == "STORY_INJECTION_FORBIDDEN"

    # 人类 KP 的显式设置优先于调查模式默认（none）。
    RoomService().set_story_injection(room_id, gm_id, "kp")
    assert _member_character(room_id, p1).story_injection == "kp"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.state_json["kp_story_injection"] == "kp"

    # 清除 KP 覆盖后回落到调查模式默认。
    RoomService().set_story_injection(room_id, gm_id, "default")
    assert _member_character(room_id, p1).story_injection == "none"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.state_json["kp_story_injection"] == ""


def test_story_prep_chat_carries_play_mode_guidance(monkeypatch) -> None:
    from app.config import settings

    room_id, gm_id, _p1, _p2 = _create_dm_room(play_mode="investigation")
    with db_session() as session:
        room = session.get(Room, room_id)
        captured: dict = {}

        class FakeLLM:
            def respond(self, context: dict):
                captured.update(context)

                class Result:
                    narration = "已收到"
                    usage = None

                return Result()

        monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
        result = StoryPrepService(llm=FakeLLM()).chat(room, gm_id, [])
        assert result["source"] == "llm_story_prep"
        assert captured["play_mode"] == "investigation"
        assert "调查" in captured["story_prep"]["play_mode_guidance"]
        assert captured["story_prep"]["brief"]["play_mode"] == "investigation"

    from app.infrastructure.llm.openai_compat import build_system_prompt_with_sections

    prompt, _sections = build_system_prompt_with_sections(captured)
    assert "调查模式" in prompt


def test_prep_character_generate_select_and_visibility() -> None:
    room_id, gm_id, p1, p2 = _create_dm_room(play_mode="roleplay")
    RoomService().join_room(room_id, p1, _inline_spec("custom_lighthouse", "reporter"))
    RoomService().join_room(room_id, p2, _inline_spec("custom_lighthouse", "reporter"))
    service = GameService()

    # 非房主玩家不能触发筹备候选角色生成。
    try:
        PrepCharacterService().generate(room_id, p1)
        assert False, "player should not generate prep character"
    except GameError as exc:
        assert exc.code == "NOT_HOST"

    generated = PrepCharacterService().generate(
        room_id, gm_id, prompt="希望与旧灯塔有关"
    )
    item = generated["item"]
    assert item["name"]
    assert item["story"]
    assert item["secret_line"]
    prep_id = item["id"]

    kp_view = service.get_session(room_id, profile_id=gm_id)
    kp_items = kp_view.state["prep_characters"]
    assert kp_items[0]["secret_line"] == item["secret_line"]
    assert "sheet" not in kp_items[0]

    # 玩家可见故事，但未准备阶段看不到暗线。
    player_view = service.get_session(room_id, profile_id=p1)
    player_item = player_view.state["prep_characters"][0]
    assert player_item["story"] == item["story"]
    assert player_item["has_secret"] is True
    assert player_item["secret_line"] == ""
    assert player_item["secret_visible"] is False
    assert "sheet" not in player_item

    # 选用候选角色后仍需全部玩家进入准备状态才对本人展示暗线。
    PrepCharacterService().select(room_id, p1, prep_id)
    assert _member_character(room_id, p1) is not None
    before_ready = service.get_session(room_id, profile_id=p1)
    assert before_ready.state["prep_characters"][0]["selected_by_profile_id"] == p1
    assert before_ready.state["prep_characters"][0]["secret_line"] == ""

    with db_session() as session:
        for member in session.scalars(
            select(RoomMember).where(RoomMember.room_id == room_id)
        ).all():
            if member.role != "gm":
                member.ready = True
        session.flush()

    after_ready = service.get_session(room_id, profile_id=p1)
    assert after_ready.state["prep_characters"][0]["secret_line"] == item["secret_line"]
    # 其他玩家始终看不到别人选用角色的暗线。
    other_view = service.get_session(room_id, profile_id=p2)
    assert other_view.state["prep_characters"][0]["secret_line"] == ""
    # 另一个玩家不能抢用已被选用的候选角色。
    try:
        PrepCharacterService().select(room_id, p2, prep_id)
        assert False, "candidate should be taken"
    except GameError as exc:
        assert exc.code == "PREP_CHARACTER_TAKEN"


def test_context_character_respects_injection_modes() -> None:
    room_id, gm_id, p1, _p2 = _create_dm_room(play_mode="roleplay")
    RoomService().join_room(room_id, p1, _inline_spec("custom_lighthouse", "reporter"))
    RoomService().set_room_character(
        room_id, p1, _inline_spec("custom_lighthouse", "reporter")
    )
    assert _member_character(room_id, p1).story_injection == "kp"
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        rc = _member_character(room_id, p1)
        ctx_character = ContextService.character_for_story_context(
            rc, dict(rc.state_json or {})
        )
        # kp 模式：背景/暗线只给人类 KP，不注入对局主持 Agent。
        assert "background" not in ctx_character
        assert "secret_line" not in ctx_character


def test_frontends_expose_play_mode_and_horizontal_prep() -> None:
    lobby = Path("web/src/pages/LobbyPage.tsx").read_text(encoding="utf-8")
    room = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    legacy_html = Path("app/static/index.html").read_text(encoding="utf-8")
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    legacy_css = Path("app/static/style.css").read_text(encoding="utf-8")
    react_css = Path("web/src/styles.css").read_text(encoding="utf-8")
    assert "play_mode" in lobby and "investigation" in lobby
    assert "story-prep-modal" in room and "PrepCharactersPanel" in room
    assert "prep-characters" in room and "kp_story_injection" in room
    assert 'id="room-play-mode"' in legacy_html
    assert 'id="story-prep-characters"' in legacy_html
    assert "play_mode" in legacy_js and "prep-characters/generate" in legacy_js
    assert "story-prep-grid" in legacy_css and "story-prep-grid" in react_css


def _create_preset_room(
    profile_id: int,
    *,
    character: dict | None = None,
    dm_mode: bool = False,
    play_mode: str = "roleplay",
) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            story_source="preset",
            play_mode=play_mode,
            character=character,
            dm_mode=dm_mode,
            visibility="public",
        )
    )


def test_preset_story_injection_and_play_mode_rules() -> None:
    profiles = _profiles()
    custom = profiles["custom"]

    # 预设故事忽略玩法模式选择：即使传入 investigation 也按预设故事处理。
    pregen_room = _create_preset_room(
        custom["id"],
        character={"source": "pregen", "id": "reporter"},
        play_mode="investigation",
    )
    with db_session() as session:
        room = session.get(Room, pregen_room)
        assert room.state_json["story_source"] == "preset"
        assert room.state_json["play_mode"] == "roleplay"
        assert room_play_mode(room) == "roleplay"
        assert is_preset_character(
            {"_pregen_id": "reporter"},
            ContentPackLoader().get("custom_lighthouse", "1.0.0"),
            "lighthouse_30",
        )
    assert room_run_injection(pregen_room) == "story_agent"

    # 预设故事 + 非预设角色：视为调查员，默认不注入背景/暗线。
    custom_sheet = copy.deepcopy(
        ContentPackLoader()
        .get("custom_lighthouse", "1.0.0")
        .pregen("reporter")
        .sheet
    )
    custom_sheet["name"] = "自带调查员"
    non_preset_room = _create_preset_room(
        custom["id"],
        character={"source": "inline", "sheet": custom_sheet},
    )
    assert room_run_injection(non_preset_room) == "none"
    with db_session() as session:
        row = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == non_preset_room)
        )
        assert not is_preset_character(
            dict(row.state_json or {}),
            ContentPackLoader().get("custom_lighthouse", "1.0.0"),
            "lighthouse_30",
        )


def test_preset_story_kp_override_and_character_swap() -> None:
    profiles = _profiles()
    custom = profiles["custom"]
    p2 = _second_profile()
    room_id = _create_preset_room(
        custom["id"],
        dm_mode=True,
        play_mode="investigation",
    )
    pregen_sheet = copy.deepcopy(
        ContentPackLoader()
        .get("custom_lighthouse", "1.0.0")
        .pregen("reporter")
        .sheet
    )
    custom_sheet = copy.deepcopy(pregen_sheet)
    custom_sheet["name"] = "非预设调查员"
    # 人类 KP 房间：预设角色默认交给 KP，非预设角色默认不注入。
    RoomService().join_room(
        room_id, p2, {"source": "inline", "sheet": custom_sheet}
    )
    RoomService().set_room_character(
        room_id, p2, {"source": "inline", "sheet": custom_sheet}
    )
    assert _member_character(room_id, p2).story_injection == "none"

    # 换回预设角色后恢复预设角色默认（人类 KP -> kp）。
    RoomService().set_room_character(
        room_id, p2, {"source": "pregen", "id": "reporter"}
    )
    assert _member_character(room_id, p2).story_injection == "kp"

    # KP 显式覆盖优先于预设故事/玩法模式默认。
    RoomService().set_story_injection(room_id, custom["id"], "story_agent")
    assert _member_character(room_id, p2).story_injection == "story_agent"
    RoomService().set_story_injection(room_id, custom["id"], "default")
    assert _member_character(room_id, p2).story_injection == "kp"


def test_frontends_hide_play_mode_for_preset_story() -> None:
    legacy_html = Path("app/static/index.html").read_text(encoding="utf-8")
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    react_lobby = Path("web/src/pages/LobbyPage.tsx").read_text(encoding="utf-8")
    react_room = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    assert 'id="room-play-mode-wrap"' in legacy_html
    assert "el.roomPlayModeWrap.hidden = preset" in legacy_js
    assert 'source === "preset"' in legacy_js
    assert 'source !== "preset"' in react_lobby
    assert "预设故事不提供玩法模式选择" in react_lobby
    assert "预设故事中的非预设角色视为调查员" in react_room
