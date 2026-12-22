"""角色背景/暗线按房间提交策略与失败叙事一致性回归。"""

from __future__ import annotations

import copy

from sqlalchemy import select

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.narration_guard import NarrationGuard
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Character, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )


def _make_character(profile_id: int, *, origin: str) -> int:
    sheet = copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .pregen("william_harper")
        .sheet
    )
    sheet["name"] = f"测试角色-{origin}"
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        tags = ["retained"] if origin == "retained" else []
        character = Character(
            owner_id=user.id,
            profile_id=profile_id,
            ruleset_id="coc7e",
            ruleset_version="1.0",
            schema_version="1.0",
            content_pack_id="core_coc7e",
            content_pack_version="1.0.0",
            name=sheet["name"],
            sheet_json=sheet,
            origin=origin,
            tags_json=tags,
            status="active",
            version=1,
        )
        session.add(character)
        session.flush()
        return character.id


def _create_room_with_character(
    profile_id: int, character_id: int, *, story_injection: str | None = None
) -> int:
    character: dict = {"source": "library", "character_id": character_id}
    if story_injection is not None:
        character["story_injection"] = story_injection
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character=character,
            allow_custom_character=True,
        )
    )


def _context_character(room_id: int, profile_id: int) -> dict:
    service = GameService()
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile_id)
        room_character = service.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service.context_service.build(
            session,
            room,
            "action",
            "测试",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            actor_character=room_character,
            viewer_profile_id=profile_id,
        )
        return ctx["character"]


def test_retained_character_defaults_to_no_background_injection() -> None:
    profile = _coc_profile()
    character_id = _make_character(profile["id"], origin="retained")
    room_id = _create_room_with_character(profile["id"], character_id)
    service = GameService()
    with db_session() as session:
        room_character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert room_character.story_injection == "none"
    character_ctx = _context_character(room_id, profile["id"])
    assert "background" not in character_ctx
    assert "secret_line" not in character_ctx
    assert "important_person" not in character_ctx
    # 机械与外观信息仍保留
    assert character_ctx["name"]
    assert character_ctx["characteristics"]
    assert character_ctx["skills"]


def test_player_cannot_override_injection_and_switch_is_rejected() -> None:
    profile = _coc_profile()
    character_id = _make_character(profile["id"], origin="retained")
    room_id = _create_room_with_character(
        profile["id"], character_id, story_injection="story_agent"
    )
    # 玩家在创建时传入 story_injection 不再生效：保留角色默认仍不注入。
    with db_session() as session:
        room_character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert room_character.story_injection == "none"
    character_ctx = _context_character(room_id, profile["id"])
    assert "background" not in character_ctx
    assert "secret_line" not in character_ctx
    # AI 主持房间没有人类 KP：普通玩家修改注入策略被后端拒绝。
    try:
        RoomService().set_story_injection(room_id, profile["id"], "story_agent")
        assert False, "player switch should be rejected"
    except GameError as exc:
        assert exc.code == "STORY_INJECTION_FORBIDDEN"


def test_retained_kp_mode_hides_from_story_agent() -> None:
    profile = _coc_profile()
    character_id = _make_character(profile["id"], origin="retained")
    room_id = _create_room_with_character(
        profile["id"], character_id, story_injection="story_agent"
    )
    character_ctx = _context_character(room_id, profile["id"])
    assert "background" not in character_ctx
    assert "secret_line" not in character_ctx


def test_lobby_and_room_created_characters_default_inject() -> None:
    profile = _coc_profile()
    lobby_id = _make_character(profile["id"], origin="lobby")
    room_created_id = _make_character(profile["id"], origin="room")
    with db_session() as session:
        assert (
            RoomService.default_story_injection(
                session,
                character_id=lobby_id,
                character_spec={"source": "library", "character_id": lobby_id},
                dm_mode=False,
            )
            == "story_agent"
        )
        assert (
            RoomService.default_story_injection(
                session,
                character_id=lobby_id,
                character_spec={"source": "library", "character_id": lobby_id},
                dm_mode=True,
            )
            == "kp"
        )
        assert (
            RoomService.default_story_injection(
                session,
                character_id=room_created_id,
                character_spec={
                    "source": "library",
                    "character_id": room_created_id,
                },
                dm_mode=False,
            )
            == "story_agent"
        )


def test_story_injection_mode_validation() -> None:
    profile = _coc_profile()
    character_id = _make_character(profile["id"], origin="lobby")
    room_id = _create_room_with_character(profile["id"], character_id)
    try:
        RoomService().set_story_injection(room_id, profile["id"], "invalid")
        assert False, "should reject"
    except GameError as exc:
        assert exc.code == "STORY_INJECTION_INVALID"


def test_withheld_term_redaction_preserves_subject() -> None:
    guard = NarrationGuard()
    result = guard.inspect(
        "楼下没应声。维尔太太在门边停下，提着的灯照亮水痕。",
        {},
        blocked_terms={"维尔太太": "某人"},
    )
    assert "某人在门边停下" in result.text
    assert "……在门边停下" not in result.text
    assert "withheld_reveal" in result.issues


def test_failed_listen_cannot_deny_known_clue_fact() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    state = {"current_node_id": "kn_04", "clues": ["clue_04"]}
    issue = GameService._known_clue_denial_issue(
        "磁带转到尽头，你们只捕捉到几个断裂的音节，辨不清究竟说了什么。",
        module.data,
        state,
    )
    assert issue is not None
    assert issue["code"] == "state.known_clue_denied"
    # 没有已知线索时，同样的失败描述是正常的。
    assert (
        GameService._known_clue_denial_issue(
            "辨不清究竟说了什么",
            module.data,
            {"current_node_id": "kn_04", "clues": []},
        )
        is None
    )
