from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profiles() -> dict[str, dict]:
    return {item["slot"]: item for item in ProfileService().ensure_profiles()}


def _second_profile() -> int:
    """非官方 slot，用于同账号模拟第二玩家；不参与跨模式校验。"""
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


def _gm_room() -> tuple[int, int, int]:
    profiles = _profiles()
    gm = profiles["custom"]
    pr = {"id": _second_profile()}
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(
        room_id,
        pr["id"],
        {"source": "pregen", "id": "reporter"},
    )
    return room_id, gm["id"], pr["id"]


def test_gm_room_story_prep_publish_and_approval() -> None:
    room_id, gm_id, pr_id = _gm_room()
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert room.dm_mode is True
        assert room.visibility == "private"
        gm_member = repo.get_member_by_profile(session, room_id, gm_id)
        pr_member = repo.get_member_by_profile(session, room_id, pr_id)
        assert gm_member.role == "gm"
        assert (
            repo.get_room_character_for_member(session, room.id, gm_member.id) is None
        )
        pr_character = repo.get_room_character_for_member(
            session, room.id, pr_member.id
        )
        assert pr_character is None

    service = GameService()
    chat = service.story_chat(room_id, gm_id, [])
    assert "梗概" in chat["reply"]
    assert chat["brief"]["nodes"]
    assert "艾琳" not in chat["reply"]

    follow_up = service.story_chat(
        room_id,
        gm_id,
        [{"role": "user", "content": "增加一个海蚀洞场景"}],
    )
    assert "已记录你的修改" in follow_up["reply"]
    assert "开场：" not in follow_up["reply"]

    published = service.publish_gm_room(room_id, gm_id, chat["brief"])
    assert published.status == "lobby"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.visibility == "public"
        assert room.state_json["published"] is True

    service.room_chat(room_id, pr_id, "大家好，我准备好了。")
    RoomService().set_room_character(
        room_id, pr_id, {"source": "pregen", "id": "reporter"}
    )
    pending_card = service.get_member_character(room_id, gm_id, pr_member.id)
    assert pending_card["approval_status"] == "pending"
    assert pending_card["sheet"]["name"]
    try:
        RoomService().set_ready(room_id, pr_id, True)
        raised = False
    except Exception as exc:
        raised = getattr(exc, "code", "") == "APPROVAL_REQUIRED"
    assert raised is True

    approved = service.decide_member_character(
        room_id, gm_id, pr_member.id, approve=True
    )
    assert approved.status == "lobby"
    RoomService().set_ready(room_id, pr_id, True)

    started = service.start(room_id, profile_id=gm_id)
    assert started.status == "playing"
    assist = service.gm_assist(
        room_id, gm_id, [{"role": "user", "content": "下一个节点？"}]
    )
    assert "当前节点" in assist["reply"]


def test_gm_mode_room_form_ignores_story_minimums() -> None:
    room_id, gm_id, pr_id = _gm_room()
    from app.application.character_service import CharacterService

    data = CharacterService().room_character_form(room_id, pr_id)
    assert data["requirements"]["source"] == "ai_gm"
    assert data["requirements"]["party"] == []
    assert data["requirements"]["notes"].startswith("主持人模式")


def test_preset_host_dm_skips_story_prep_and_does_not_inject_brief() -> None:
    from app.application.context_service import ContextService
    from app.domain.errors import GameError

    profiles = _profiles()
    gm = profiles["custom"]
    pr = {"id": _second_profile()}
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            dm_mode=True,
            visibility="public",
        )
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room.story_source == "preset"
        state = dict(room.state_json or {})
        assert room.visibility == "public"
        assert state["published"] is True
        assert state["story_prep_skipped"] is True
        assert "story_brief" not in state
    RoomService().join_room(
        room_id,
        pr["id"],
        {"source": "pregen", "id": "reporter"},
    )
    service = GameService()
    for call in (
        lambda: service.story_chat(room_id, gm["id"], []),
        lambda: service.publish_gm_room(room_id, gm["id"], {}),
    ):
        try:
            call()
            raised = None
        except GameError as exc:
            raised = exc
        assert raised is not None
        assert raised.code == "STORY_PREP_DISABLED"

    RoomService().set_room_character(
        room_id, pr["id"], {"source": "pregen", "id": "reporter"}
    )
    with db_session() as session:
        repo = GameRepository()
        member = repo.get_member_by_profile(session, room_id, pr["id"])
        member_id = member.id
    service.decide_member_character(room_id, gm["id"], member_id, approve=True)
    RoomService().set_ready(room_id, pr["id"], True)
    started = service.start(room_id, profile_id=gm["id"])
    assert started.status == "playing"

    with db_session() as session:
        room = session.get(Room, room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查现场",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            viewer_profile_id=gm["id"],
        )
    assert context["story_bible"].get("gm_agreed_synopsis") in (None, "")
    assert context["story_bible"].get("gm_notes") in (None, [])
    assert (context.get("story_package") or {}).get("story_brief") == {}


def test_host_gm_is_separate_player_layer_for_capacity_and_lobby() -> None:
    from app.application.lobby_service import LobbyService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.domain.errors import GameError
    from app.infrastructure.db.models import Room, RoomMember
    from app.infrastructure.db.session import db_session

    profiles = _profiles()
    gm = profiles["custom"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            dm_mode=True,
            visibility="public",
        )
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        max_players = int(room.max_players)
        members = list(
            session.scalars(
                select(RoomMember).where(RoomMember.room_id == room_id)
            ).all()
        )
    assert max_players >= 1
    assert [m.role for m in members] == ["gm"]

    # 大厅房间人数只统计普通玩家层，不把房主主持人算进玩家席位。
    lobby = LobbyService().get_lobby(gm["id"])
    listed = next(item for item in lobby["lobby"]["rooms"] if item["id"] == room_id)
    assert listed["member_count"] == 0

    # 房主主持人之外的普通玩家/ AI 席位仍按 max_players 限制。
    for index in range(max_players):
        RoomService().add_ai_member(
            room_id, gm["id"], name=f"AI 玩家{index + 1}"
        )
    with db_session() as session:
        roles = [
            m.role
            for m in session.scalars(
                select(RoomMember).where(RoomMember.room_id == room_id)
            ).all()
        ]
    assert roles.count("gm") == 1
    assert roles.count("player") == max_players
    try:
        RoomService().add_ai_member(room_id, gm["id"], name="超出玩家")
        raised = None
    except GameError as exc:
        raised = exc
    assert raised is not None and raised.code == "ROOM_FULL"
    lobby_after = LobbyService().get_lobby(gm["id"])
    listed_after = next(
        item for item in lobby_after["lobby"]["rooms"] if item["id"] == room_id
    )
    assert listed_after["member_count"] == max_players


def test_legacy_and_react_host_gm_character_selection_layers() -> None:
    from pathlib import Path

    script = Path("app/static/app.js").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")
    assert "host_dm" in script
    assert "hideCharacterSelect" in script
    assert "waiting-role-layer" in script
    assert "waiting-host-layer" in script
    assert "不与玩家共用角色层" in script
    assert ".waiting-host-layer" in style
    react_room = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    assert "isGmHost" in react_room
    assert "waiting-host-layer" in react_room
    assert "!isGmHost && currentMember" in react_room
