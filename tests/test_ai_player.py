import time

from sqlalchemy import select

from app.application.ai_player_service import AIPlayerWorker
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def test_ai_player_takes_an_action_without_a_profile() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "ada_morrow"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    with db_session() as session:
        member = next(
            item
            for item in service.repo.list_members(session, room_id)
            if item.is_ai
        )
        member_id = member.id

    result = service.ai_player_action(room_id, profile["id"], member_id=member_id)
    assert result["member_id"] == member_id
    assert result["action"].strip()
    assert result["status"] == "proposed"
    assert result["proposal_id"]
    assert "我" in result["action"]  # 第一人称、角色口吻

    # 铁律：AI 只能提议，不能直接执行。
    events = service.get_events(room_id)
    assert not any(
        event["type"] == "action.declared"
        and event["payload"].get("ai") is True
        for event in events
    )
    assert any(
        event["type"] == "room.chat"
        and event["payload"].get("proposal_id") == result["proposal_id"]
        for event in events
    )
    # 不做投票。
    assert not any(
        event["type"] == "room.chat"
        and "投票" in str(event["payload"].get("text") or "")
        for event in events
    )
    # 铁律：AI 讨论/提议不得进入 GM 上下文。
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        context = service.context_service.build(
            session,
            room,
            "action",
            "我继续调查",
            ruleset=ruleset,
            pack=pack,
            phase="narrate",
            viewer_profile_id=profile["id"],
        )
    context_text = " ".join(
        str(message.get("text") or "") for message in context.get("messages") or []
    )
    assert result["action"] not in context_text

    # 同一故事输出后再次请求：不能重复提议。
    again = service.ai_player_action(room_id, profile["id"], member_id=member_id)
    assert again["status"] == "already_proposed"


def test_ai_worker_autoplays_one_turn_when_cooldown_elapsed() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "ada_morrow"}
    )
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "lucas_fenn"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        # 只让本用例的房间参与 AI 提议轮转，避免命中上一个用例仍在进行的房间。
        for room in session.scalars(select(Room).where(Room.status == "playing")):
            state = dict(room.state_json or {})
            state["ai_autoplay"] = room.id == room_id
            state["ai_autoplay_last_at"] = 0
            room.state_json = state

    worker = AIPlayerWorker(interval=0.001, tick=0.1)
    assert worker.run_once() == room_id
    time.sleep(0.01)
    # 同一故事输出后，第二个 AI 也应该轮到一次提议。
    assert worker.run_once() == room_id
    events = service.get_events(room_id)
    proposals = [
        event
        for event in events
        if event["type"] == "room.chat" and event["payload"].get("proposal_id")
    ]
    assert len(proposals) == 2
    assert not any(
        event["type"] == "action.declared"
        and event["payload"].get("ai") is True
        for event in events
    )


def test_room_settings_toggle_ai_auto_proposal() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    service = GameService()
    assert service.room_settings(room_id, profile["id"])["ai_auto_proposal"] is True
    updated = service.update_room_settings(
        room_id, profile["id"], {"ai_auto_proposal": False}
    )
    assert updated["ai_auto_proposal"] is False
    assert service.room_settings(room_id, profile["id"])["ai_auto_proposal"] is False


def test_human_can_talk_to_ai_in_discussion() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "ada_morrow"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        ai_member = next(
            item
            for item in service.repo.list_members(session, room_id)
            if item.is_ai
        )
        ai_member_id = ai_member.id
    service.ai_chat(room_id, profile["id"], ai_member_id, "你怎么看这些脚印？")
    events = service.get_events(room_id)
    chats = [event for event in events if event["type"] == "room.chat"]
    assert any(event["payload"].get("text") == "你怎么看这些脚印？" for event in chats)
    assert any(event["payload"].get("ai") is True for event in chats)
