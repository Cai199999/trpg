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
            item for item in service.repo.list_members(session, room_id) if item.is_ai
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
        event["type"] == "action.declared" and event["payload"].get("ai") is True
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
    # 同一故事输出后最多只允许一名相关 AI 发言；第二次 tick 不再产生提议。
    assert worker.run_once() is None
    events = service.get_events(room_id)
    proposals = [
        event
        for event in events
        if event["type"] == "room.chat" and event["payload"].get("proposal_id")
    ]
    assert len(proposals) == 1
    assert not any(
        event["type"] == "action.declared" and event["payload"].get("ai") is True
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
            item for item in service.repo.list_members(session, room_id) if item.is_ai
        )
        ai_member_id = ai_member.id
    service.ai_chat(room_id, profile["id"], ai_member_id, "你怎么看这些脚印？")
    events = service.get_events(room_id)
    chats = [event for event in events if event["type"] == "room.chat"]
    assert any(event["payload"].get("text") == "你怎么看这些脚印？" for event in chats)
    assert any(event["payload"].get("ai") is True for event in chats)


def _room_with_ai(pregen_ids: list[str]) -> tuple[int, dict]:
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
    for pregen_id in pregen_ids:
        RoomService().add_ai_member(
            room_id, profile["id"], character={"source": "pregen", "id": pregen_id}
        )
    return room_id, profile


def test_ai_introductions_run_for_all_ai_at_start_without_secrets() -> None:
    room_id, profile = _room_with_ai(["ada_morrow", "lucas_fenn"])
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    events = service.get_events(room_id)
    intros = [
        event
        for event in events
        if event["type"] == "room.chat"
        and event["payload"].get("phase") == "intro"
    ]
    assert len(intros) == 2
    assert [item["payload"]["author_name"] for item in intros] == [
        "艾达·莫罗",
        "卢卡斯·费恩",
    ]
    assert all(item["payload"].get("ai") is True for item in intros)
    assert all(str(item["payload"].get("text") or "").strip() for item in intros)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["ai_intro"]["complete"] is True
        assert len(state["ai_intro"]["done"]) == 2
        secrets = service._secret_lines_for_room(session, room_id)
    assert secrets
    for event in intros:
        text = str(event["payload"].get("text") or "")
        assert not any(secret in text for secret in secrets)
    # 重复调用不会再次生成介绍。
    assert service.ensure_ai_introductions(room_id) == []
    again = [
        event
        for event in service.get_events(room_id)
        if event["type"] == "room.chat"
        and event["payload"].get("phase") == "intro"
    ]
    assert len(again) == 2


def test_discussion_all_dispatches_relevant_ai_and_keeps_context_isolated() -> None:
    from app.application.ai_director_agent import AIDirectorAgent

    room_id, profile = _room_with_ai(["ada_morrow", "lucas_fenn"])
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    service.discussion_chat(room_id, profile["id"], "卢卡斯，你怎么看这些旧档案？")
    events = service.get_events(room_id)
    replies = [
        event
        for event in events
        if event["type"] == "room.chat"
        and event["payload"].get("phase") == "discussion"
    ]
    assert replies
    assert all(item["payload"].get("ai") is True for item in replies)
    player_all = [
        event
        for event in events
        if event["type"] == "room.chat"
        and event["payload"].get("addressed_to") == "all"
    ]
    assert player_all and player_all[-1]["payload"]["text"].startswith("卢卡斯")
    # 第二次发言只新增讨论消息，不重复开局自我介绍。
    service.discussion_chat(room_id, profile["id"], "大家再看看四周。")
    all_events = service.get_events(room_id)
    assert (
        sum(
            1
            for event in all_events
            if event["type"] == "room.chat"
            and event["payload"].get("phase") == "intro"
        )
        == 2
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        ai_members = [m for m in service.repo.list_members(session, room_id) if m.is_ai]
        party = service.ai_players._speaker_party(session, room_id, ai_members)
        secrets = service._secret_lines_for_room(session, room_id)
    assert party
    party_text = " ".join(
        f"{key}:{value}" for item in party for key, value in item.items()
    )
    expected_keys = {"member_id", "name", "occupation", "age", "gender", "background"}
    assert all(set(item.keys()) <= expected_keys for item in party)
    assert not any(secret in party_text for secret in secrets)
    # 调度 Agent 防御性过滤私密字段。
    clean = AIDirectorAgent._safe_public_party(
        [
            {
                "member_id": 9,
                "name": "测试角色",
                "occupation": "医生",
                "secret_line": "绝不能进入调度上下文",
                "solo_hook": {"private_clue": "隐藏线索"},
            }
        ],
        set(),
    )
    assert clean == [
        {
            "member_id": 9,
            "name": "测试角色",
            "occupation": "医生",
        }
    ]
    profile_view = service.ai_players.public_character_profile(
        {
            "name": "测试角色",
            "occupation": "医生",
            "background": {"personal_description": "公开背景"},
            "secret_line": "隐藏暗线",
            "solo_hook": {"private_clue": "隐藏线索"},
        }
    )
    assert profile_view["background"] == "公开背景"
    assert "secret_line" not in profile_view
    assert "隐藏暗线" not in str(profile_view)


def test_director_prefers_publicly_relevant_character_and_falls_back_on_all() -> None:
    from app.application.ai_director_agent import AIDirectorAgent

    director = AIDirectorAgent()
    party = [
        {
            "member_id": 1,
            "name": "艾达·莫罗",
            "occupation": "精神科医生",
            "background": "威廉的睡眠医生，研究方向是梦游。",
        },
        {
            "member_id": 2,
            "name": "卢卡斯·费恩",
            "occupation": "古堡档案员",
            "background": "在黑鸦堡整理旧档案。",
        },
    ]
    opinion = director.choose_speakers(
        stage="opinion",
        room_title="黑鸦堡的雨夜",
        premise="调查异象",
        narrative="卢卡斯在档案室里翻找旧档案。",
        discussion=[],
        party=party,
        limit=1,
    )
    assert opinion["speaker_ids"] == [2]
    discussion = director.choose_speakers(
        stage="discussion",
        room_title="黑鸦堡的雨夜",
        premise="调查异象",
        narrative="众人来到大厅。",
        discussion=[],
        party=party,
        player_message="大家好，我们先介绍一下自己吧。",
        limit=2,
    )
    assert discussion["speaker_ids"]
    assert set(discussion["speaker_ids"]) <= {1, 2}


def test_ai_members_do_not_block_human_action_turn_order() -> None:
    room_id, profile = _room_with_ai(["ada_morrow"])
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        host = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ai_member = next(
            m for m in service.repo.list_members(session, room_id) if m.is_ai
        )
        host_id, ai_id = host.id, ai_member.id
        state = dict(service.repo.get_room(session, room_id).state_json or {})
        assert state.get("turn_order") == [host_id]
        # 模拟旧房间遗留：AI 被写进 turn_order 且恰好轮到 AI。
        state["turn_order"] = [host_id, ai_id]
        state["turn_member_id"] = ai_id
        state["turn_member_name"] = "艾达·莫罗"
        service.repo.update_state(
            session, service.repo.get_room(session, room_id), state
        )
    view = service.act(room_id, "我检查门厅的脚印。", profile_id=profile["id"])
    assert view.session_id == room_id
    with db_session() as session:
        state = dict(service.repo.get_room(session, room_id).state_json or {})
        assert state.get("turn_order") == [host_id]
        assert state.get("turn_member_id") == host_id


def test_ai_proposal_can_be_accepted_without_turn_deadlock() -> None:
    room_id, profile = _room_with_ai(["ada_morrow"])
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        ai_member = next(
            m for m in service.repo.list_members(session, room_id) if m.is_ai
        )
        ai_id = ai_member.id
    result = service.ai_player_action(room_id, profile["id"], member_id=ai_id)
    assert result["status"] == "proposed"
    view = service.accept_ai_proposal(room_id, profile["id"], result["proposal_id"])
    assert view.session_id == room_id
    events = service.get_events(room_id)
    assert any(
        event["type"] == "room.chat"
        and event["payload"].get("proposal_id") == result["proposal_id"]
        and event["payload"].get("proposal_status") == "accepted"
        for event in events
    ) or any(
        event["type"] == "action.declared"
        for event in events
    )


def test_accept_and_reject_proposal_status_persist() -> None:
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
            item for item in service.repo.list_members(session, room_id) if item.is_ai
        )
        member_id = member.id
    service.act(room_id, "我检查门厅的湿脚印", profile_id=profile["id"])
    first = service.ai_player_action(room_id, profile["id"], member_id=member_id)
    assert first["proposal_id"]
    service.accept_ai_proposal(room_id, profile["id"], first["proposal_id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["ai_proposals"][first["proposal_id"]]["status"] == "accepted"
    service.act(room_id, "我继续查看门厅", profile_id=profile["id"])
    second = service.ai_player_action(room_id, profile["id"], member_id=member_id)
    assert second["proposal_id"]
    service.reject_ai_proposal(room_id, profile["id"], second["proposal_id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["ai_proposals"][second["proposal_id"]]["status"] == "rejected"
