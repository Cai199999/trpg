"""终局显式选择、检定四态线索边界、线索来源与个人道具归属回归。"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.domain.story_graph import (
    ending_kind,
    ending_title,
    infer_ending_choice,
)
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import ItemInstance, Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _coc_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )


def _second_profile(slot: str = "test2_ending") -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == slot
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot=slot,
                family="coc",
                display_name="玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _room(pregen: str = "william_harper") -> tuple[int, dict]:
    profile = _coc_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": pregen},
        )
    )
    return room_id, profile


def _force_node(
    service: GameService,
    room_id: int,
    node_id: str,
    *,
    resolved: list[str] | None = None,
    beats: int | None = None,
    flags: list[str] | None = None,
    clues: list[str] | None = None,
) -> None:
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["resolved_nodes"] = resolved or []
        if beats is not None:
            state.setdefault("node_beats", {})[node_id] = beats
        if flags is not None:
            state["flags"] = flags
        if clues is not None:
            state["clues"] = clues
        service.repo.update_state(session, room, state)


def _with_ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def test_question_about_ending_does_not_infer_a_choice() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    state = {
        "flags": [
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ]
    }
    assert (
        infer_ending_choice(
            module.data,
            state,
            "我问她应该在最后一声钟声之前还是之后落笔？",
        )
        is None
    )
    assert (
        infer_ending_choice(module.data, state, "我等钟声走完再补名字")
        == "write_after_bell"
    )
    seal = next(item for item in module.data["endings"] if item["id"] == "ending_seal")
    assert ending_kind(seal) == "preset"
    assert ending_title(seal) == "钟声后的安魂"


def test_failed_check_plus_explicit_seal_choice_still_reaches_ending_seal() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(
        service,
        room_id,
        "kn_05",
        resolved=["kn_01", "kn_03", "kn_04"],
        beats=3,
        flags=[
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ],
    )
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.choice = "write_after_bell"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        payload = result["result"]
        assert payload["ending_id"] == "ending_seal"
        assert payload["ending_kind"] == "preset"
        assert payload["ending_title"] == "钟声后的安魂"
        state = dict(room.state_json or {})
        assert state["ending_id"] == "ending_seal"
        assert state["ending_choice"] == "write_after_bell"
        assert room.status == "ended"
    finally:
        db.__exit__(None, None, None)


def test_final_node_without_explicit_choice_returns_needs_choice_not_ending_lost() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(
        service,
        room_id,
        "kn_05",
        resolved=["kn_01", "kn_03", "kn_04"],
        beats=3,
        flags=[
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ],
    )
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.action = "我问她应该在最后一声钟声之前还是之后落笔？"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "failure"}
        )
        assert result["ok"] is True, result
        payload = result["result"]
        assert payload.get("needs_choice") is True
        assert not payload.get("ending_id")
        assert room.status == "playing"
        state = dict(room.state_json or {})
        assert not state.get("ending_id")
    finally:
        db.__exit__(None, None, None)
    # 房间视图中应显式给出四个终局路线（包括当前不可用项与原因）。
    view = service.get_session(room_id, profile_id=profile["id"])
    choices = view.state.get("ending_choices") or []
    assert len(choices) == 4
    assert {item["choice"] for item in choices} == {
        "write_after_bell",
        "write_before_bell",
        "cut_rope",
        "stop_writing",
    }
    assert all(item["available"] for item in choices)


def test_auto_default_choice_uses_default_ending_not_lost() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(
        service,
        room_id,
        "kn_05",
        resolved=["kn_01", "kn_03", "kn_04"],
        beats=3,
    )
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.choice = "__auto__"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        assert result["result"]["ending_id"] == "ending_cost"
        assert dict(room.state_json or {})["ending_choice"] == "__auto__"
    finally:
        db.__exit__(None, None, None)


def test_failure_gives_no_core_clue_and_success_gives_clue() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    assert any(
        clue.get("id") == "clue_04" and clue.get("critical_detail")
        for clue in module.data["clues"]
    )
    # 失败：kn_04 三拍都不揭示 clue_04。
    failed_room, profile = _room()
    service = GameService()
    service.start(failed_room, profile_id=profile["id"])
    _force_node(service, failed_room, "kn_04", resolved=["kn_01", "kn_03"])
    ctx, room, db = _with_ctx(service, failed_room, profile["id"])
    try:
        for _ in range(3):
            result = service.tools.execute(
                ctx, "resolve_node", {"node_id": "kn_04", "outcome": "failure"}
            )
            assert result["ok"] is True, result
        state = dict(room.state_json or {})
        assert "clue_04" not in (state.get("clues") or [])
    finally:
        db.__exit__(None, None, None)

    # 成功：第一拍即揭示 clue_04。
    ok_room, profile = _room()
    service2 = GameService()
    service2.start(ok_room, profile_id=profile["id"])
    _force_node(service2, ok_room, "kn_04", resolved=["kn_01", "kn_03"])
    ctx2, room2, db2 = _with_ctx(service2, ok_room, profile["id"])
    try:
        ctx2.action = "我仔细听录音带里的声音并查看纸页上的字迹"
        result = service2.tools.execute(
            ctx2, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
        )
        assert result["ok"] is True, result
        state = dict(room2.state_json or {})
        assert "clue_04" in (state.get("clues") or [])
        assert result["result"]["clues_gained"] == ["clue_04"]
    finally:
        db2.__exit__(None, None, None)

    # 大成功：带 critical_detail 额外细节。
    crit_room, profile = _room()
    service3 = GameService()
    service3.start(crit_room, profile_id=profile["id"])
    _force_node(service3, crit_room, "kn_04", resolved=["kn_01", "kn_03"])
    ctx3, room3, db3 = _with_ctx(service3, crit_room, profile["id"])
    try:
        ctx3.action = "我仔细听录音带里的声音并查看纸页上的字迹"
        result = service3.tools.execute(
            ctx3, "resolve_node", {"node_id": "kn_04", "outcome": "critical_success"}
        )
        assert result["ok"] is True, result
        state = dict(room3.state_json or {})
        meta = (state.get("clue_meta") or {}).get("clue_04") or {}
        assert meta.get("quality") == "critical"
        assert meta.get("bonus_detail")
    finally:
        db3.__exit__(None, None, None)


def test_clue_04_source_matches_tape_and_paper_transcription() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    clue04 = next(c for c in module.data["clues"] if c["id"] == "clue_04")
    assert "纸页" in clue04["source_keywords"]
    assert "转写" in clue04["source_note"]

    # 与录音带/纸页转写无关的行动：kn_04 成功也不发放 clue_04。
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_04", resolved=["kn_01", "kn_03"])
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我观察窗台上的压痕和灰尘厚度"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
        )
        assert result["ok"] is True, result
        state = dict(room.state_json or {})
        assert "clue_04" not in (state.get("clues") or [])
    finally:
        db.__exit__(None, None, None)
    events = service.get_events(room_id)
    assert any(
        event["type"] == "clue.source_rejected"
        and (event.get("payload") or {}).get("clue_id") == "clue_04"
        for event in events
    )

    # 辨认纸页并结合已听磁带内容：纸页转写来源匹配，发放 clue_04。
    room2, profile2 = _room()
    service2 = GameService()
    service2.start(room2, profile_id=profile2["id"])
    _force_node(service2, room2, "kn_04", resolved=["kn_01", "kn_03"])
    ctx2, room2_row, db2 = _with_ctx(service2, room2, profile2["id"])
    try:
        ctx2.action = (
            "我定下心仔细辨认那张纸页上的字迹，并结合已经听过的磁带内容整理线索。"
        )
        result = service2.tools.execute(
            ctx2, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
        )
        assert result["ok"] is True, result
        state = dict(room2_row.state_json or {})
        assert "clue_04" in (state.get("clues") or [])
    finally:
        db2.__exit__(None, None, None)
    public_event = next(
        event
        for event in service2.get_events(room2)
        if event["type"] == "clue.discovered"
        and (event.get("payload") or {}).get("clue", {}).get("id") == "clue_04"
    )
    assert "source_note" not in public_event["payload"]["clue"]


def test_failed_roll_cannot_discover_clue() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_04", resolved=["kn_01", "kn_03"])
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我查看录音带和纸页上的字迹"
        ctx.check_states = ["failure"]
        result = service.tools.execute(
            ctx, "discover_clue", {"clue_id": "clue_04"}
        )
        assert result["ok"] is False
        assert "检定失败" in str(result.get("error"))
        # 理智检定失败不覆盖主线技能成功。
        ctx.check_states = ["success"]
        result2 = service.tools.execute(
            ctx, "discover_clue", {"clue_id": "clue_04"}
        )
        assert result2["ok"] is True, result2
    finally:
        db.__exit__(None, None, None)


def test_clue_06_requires_mara_present_and_cannot_speak_for_other_human() -> None:
    # 玛拉不在队伍：不能凭空获得她的证词。
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_03", resolved=["kn_01"])
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["success"]
        ctx.action = "我朝数数声摸过去，翻查旧档案"
        result = service.tools.execute(
            ctx, "discover_clue", {"clue_id": "clue_06"}
        )
        assert result["ok"] is False
        assert "不在队伍" in str(result.get("error"))
    finally:
        db.__exit__(None, None, None)

    # AI 玛拉在场，但玩家没有向她询问：仍不能凭空获得。
    room2, profile2 = _room()
    ai_id = RoomService().add_ai_member(
        room2, profile2["id"], character={"source": "pregen", "id": "mara_voss"}
    )
    assert ai_id
    service2 = GameService()
    service2.start(room2, profile_id=profile2["id"])
    _force_node(service2, room2, "kn_03", resolved=["kn_01"])
    ctx2, room2row, db2 = _with_ctx(service2, room2, profile2["id"])
    try:
        ctx2.check_states = ["success"]
        ctx2.action = "我翻查地窖的旧档案"
        denied = service2.tools.execute(
            ctx2, "discover_clue", {"clue_id": "clue_06"}
        )
        assert denied["ok"] is False
        ctx2.action = "我低声问玛拉，夜里有没有看见什么"
        allowed = service2.tools.execute(
            ctx2, "discover_clue", {"clue_id": "clue_06"}
        )
        assert allowed["ok"] is True, allowed
    finally:
        db2.__exit__(None, None, None)

    # 另一个真人玩家扮演玛拉时，不能让 NPC/叙事替她作证。
    human_room, lucas_profile = _room("lucas_fenn")
    mara_profile_id = _second_profile("test2_mara_player")
    RoomService().join_room(
        human_room,
        mara_profile_id,
        {"source": "pregen", "id": "mara_voss"},
    )
    RoomService().set_ready(human_room, mara_profile_id, True)
    service3 = GameService()
    service3.start(human_room, profile_id=lucas_profile["id"])
    _force_node(service3, human_room, "kn_03", resolved=["kn_01"])
    ctx3, room3, db3 = _with_ctx(service3, human_room, lucas_profile["id"])
    try:
        ctx3.check_states = ["success"]
        ctx3.action = "我替玛拉说，她看见维尔太太开门"
        blocked = service3.tools.execute(
            ctx3, "discover_clue", {"clue_id": "clue_06"}
        )
        assert blocked["ok"] is False
        assert "真人角色" in str(blocked.get("error"))
    finally:
        db3.__exit__(None, None, None)


def test_clue_11_testimony_requires_successful_npc_talk() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_05", resolved=["kn_01", "kn_03", "kn_04"])
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["success"]
        ctx.action = "我查看钟腹的旧刻"
        denied = service.tools.execute(
            ctx, "discover_clue", {"clue_id": "clue_11"}
        )
        assert denied["ok"] is False
        ctx.turn_tools.append(
            {
                "tool": "npc_talk",
                "ok": True,
                "result": {
                    "npc_id": "mrs_vale",
                    "check": {"kind": "skill", "state": "success"},
                },
            }
        )
        allowed = service.tools.execute(
            ctx, "discover_clue", {"clue_id": "clue_11"}
        )
        assert allowed["ok"] is True, allowed
    finally:
        db.__exit__(None, None, None)


def test_ada_sedative_belongs_to_ai_ada_and_stays_hidden_from_player() -> None:
    room_id, profile = _room()
    ai_id = RoomService().add_ai_member(
        room_id, profile["id"], character={"source": "pregen", "id": "ada_morrow"}
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_04", resolved=["kn_01", "kn_03"], beats=2)
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
        )
        assert result["ok"] is True, result
    finally:
        db.__exit__(None, None, None)
    with db_session() as session:
        item = session.scalar(
            select(ItemInstance).where(
                ItemInstance.room_id == room_id,
                ItemInstance.name == "艾达的镇静剂",
            )
        )
        assert item is not None
        assert item.owner_profile_id is None
        assert item.owner_member_id == ai_id
        assert item.visibility == f"member:{ai_id}"

    # 威廉的背包与可见事件都看不到艾达的个人道具。
    william_items = service.list_items(room_id, profile["id"])
    assert all(item["name"] != "艾达的镇静剂" for item in william_items)
    events = service.get_visible_events(room_id, profile_id=profile["id"])
    assert not any(
        event["type"] == "item.created"
        and (event.get("payload") or {}).get("item", {}).get("name")
        == "艾达的镇静剂"
        for event in events
    )
    # 房主全队视图可以看到归属。
    all_items = service.list_items(room_id, profile["id"], all_players=True)
    sedative = next(
        item for item in all_items if item["name"] == "艾达的镇静剂"
    )
    assert sedative["owner_member_id"] == ai_id
    assert sedative["owner_name"] == "艾达·莫罗"
    # 威廉不能使用/公开艾达的个人道具。
    try:
        service.use_item(room_id, profile["id"], item.id)
        assert False, "should reject"
    except GameError as exc:
        assert exc.code == "ITEM_USE_FAILED"


def test_ada_sedative_not_created_when_ada_absent() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_04", resolved=["kn_01", "kn_03"], beats=2)
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_04", "outcome": "success"}
        )
        assert result["ok"] is True, result
    finally:
        db.__exit__(None, None, None)
    with db_session() as session:
        item = session.scalar(
            select(ItemInstance).where(
                ItemInstance.room_id == room_id,
                ItemInstance.name == "艾达的镇静剂",
            )
        )
        assert item is None


def test_generated_ending_kind_is_supported_for_runtime_fallback() -> None:
    ending = {
        "id": "ending_generated",
        "kind": "generated",
        "title": "未预设的收束",
        "summary": "故事在这里收束。",
    }
    assert ending_kind(ending) == "generated"
    assert ending_kind({"id": "ending_seal"}) == "preset"


def test_settled_and_succeeded_nodes_are_distinct() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_01", beats=1)
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_01", "outcome": "failure"}
        )
        assert result["ok"] is True, result
        state = dict(room.state_json or {})
        assert "kn_01" in state["settled_nodes"]
        assert "kn_01" in state["failed_nodes"]
        assert "kn_01" not in state["succeeded_nodes"]
    finally:
        db.__exit__(None, None, None)


def test_explicit_choice_bypasses_check_requirement_for_auto_resolve() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(
        service,
        room_id,
        "kn_05",
        resolved=["kn_01", "kn_03", "kn_04"],
        beats=3,
        flags=[
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ],
    )
    result = service._auto_resolve_before_narration(
        room_id,
        profile["id"],
        [],
        "我选择等最后一声钟声走完再补完名字",
        choice="write_after_bell",
    )
    assert result and result.get("ok") is True, result
    assert result["result"]["ending_id"] == "ending_seal"


def test_critical_failure_guard_redacts_withheld_clue_and_names() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    service = GameService()
    state = {"current_node_id": "kn_04", "clues": []}
    terms = service._withheld_reveal_terms(
        module.data,
        state,
        "critical_failure",
        {"important_person": "艾达·莫罗"},
    )
    assert "艾达·莫罗" in terms
    assert "把名字还给我" in terms
    text, _hint, issues = service._postprocess_narration(
        "转动的磁带里，一个含糊的声音念出了「艾达·莫罗」，又说把名字还给我。",
        run_sheet=module.data,
        secret_line="",
        ending_meta=None,
        scene_pressure="normal",
        blocked_terms=terms,
    )
    assert "艾达·莫罗" not in text
    assert "艾达" not in text
    assert "把名字还给我" not in text
    assert "withheld_reveal" in issues


def test_critical_success_reading_ledger_grants_clue_07() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(
        service,
        room_id,
        "kn_03",
        resolved=["kn_01"],
        beats=2,
        clues=["clue_01", "clue_03", "clue_06"],
    )
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我翻开旧日记的夹页，仔细读关于仪式和艾德蒙的记录"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_03", "outcome": "critical_success"}
        )
        assert result["ok"] is True, result
        state = dict(room.state_json or {})
        assert "clue_07" in (state.get("clues") or [])
        assert "clue_07" in (result["result"].get("clues_gained") or [])
    finally:
        db.__exit__(None, None, None)


def test_critical_failure_applies_sanity_and_world_clock_penalty() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_node(service, room_id, "kn_04", resolved=["kn_01", "kn_03"], beats=0)
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        before = dict(room.state_json or {})
        before_clock = int(before.get("world_clock_min", 0) or 0)
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_04", "outcome": "critical_failure"}
        )
        assert result["ok"] is True, result
        consequence = result["result"].get("failure_consequence") or {}
        assert consequence.get("mode") == "critical_failure"
        state = dict(room.state_json or {})
        # 大失败额外世界时间 +3，另加本拍 pacing_beat 1 分钟。
        assert int(state.get("world_clock_min", 0) or 0) >= before_clock + 3
        # 未获得线索；大失败没有发放线索
        assert "clue_04" not in (state.get("clues") or [])
    finally:
        db.__exit__(None, None, None)
    events = service.get_events(room_id)
    assert any(
        event["type"] == "state.changed"
        and (event.get("payload") or {}).get("reason") == "critical_failure_cost"
        and (event.get("payload") or {}).get("field") == "world_clock_min"
        for event in events
    )


def test_background_world_clock_tick_writes_audit_event() -> None:
    from app.application.world_clock_service import WorldClockWorker

    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 0
        state["world_clock_last_tick_at"] = 0
        service.repo.update_state(session, room, state)
    WorldClockWorker(tick_seconds=0.001, minutes_per_tick=1).run_once()
    events = service.get_events(room_id)
    ticks = [
        event for event in events
        if event["type"] == "state.changed"
        and (event.get("payload") or {}).get("reason") == "world_clock_tick"
    ]
    assert ticks
    payload = ticks[-1]["payload"]
    assert payload["field"] == "world_clock_min"
    assert payload["after"] == payload["before"] + 1


def test_locked_ending_choice_hides_outcome_spoilers() -> None:
    from app.domain.story_graph import ending_choice_options

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    locked = {
        item["choice"]: item
        for item in ending_choice_options(module.data, {})
    }
    seal = locked["write_after_bell"]
    assert seal["available"] is False
    assert "安魂" not in seal["label"]
    assert seal["narrative"] == ""
    assert seal["title"] == ""

    unlocked = {
        item["choice"]: item
        for item in ending_choice_options(
            module.data,
            {
                "flags": [
                    "knows_william_source",
                    "knows_ritual_mechanism",
                    "knows_bell_timing",
                ]
            },
        )
    }
    assert unlocked["write_after_bell"]["available"] is True
    assert unlocked["write_after_bell"]["narrative"]


def test_black_crow_sanity_is_session_only_and_resets_on_end() -> None:
    from app.application.character_service import CharacterService
    from app.rulesets.custom_d100.common import active_sheet

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    assert "sanity" in (module.data.get("session_reset_fields") or [])
    room_id, profile = _room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        room_character = service.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        sheet = copy.deepcopy(active_sheet(room_character))
        derived = dict(sheet.get("derived") or {})
        before_initial = int(sheet.get("sanity") or derived.get("san") or 0)
        assert before_initial == 45
        sheet["sanity"] = 20
        derived["san"] = 20
        sheet["derived"] = derived
        service.repo.update_character(session, room_character, sheet)
    # 模拟正常结局（显式选择 cut_rope）触发结算。
    _force_node(
        service,
        room_id,
        "kn_05",
        resolved=["kn_01", "kn_03", "kn_04"],
        beats=3,
    )
    ctx, room, db = _with_ctx(service, room_id, profile["id"])
    try:
        ctx.choice = "cut_rope"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "success"}
        )
        assert result["ok"] is True, result
        assert result["result"]["ending_id"] == "ending_cut"
    finally:
        db.__exit__(None, None, None)
    with db_session() as session:
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        room_character = service.repo.get_room_character_for_member(
            session, room_id, member.id
        )
        after = active_sheet(room_character)
        assert int(after.get("sanity")) == 45
        assert int((after.get("derived") or {}).get("san")) == 45
    events = service.get_events(room_id)
    reset_events = [
        event for event in events if event["type"] == "character.session_reset"
    ]
    assert reset_events
    changed = reset_events[-1]["payload"]["fields"]["sanity"]
    assert changed["before"] < 20
    assert changed["after"] == 45

    # 保留角色应继承回退后的初始 SAN。
    from app.infrastructure.db.models import Character

    retained = CharacterService().retain_from_room(room_id, profile["id"])
    with db_session() as session:
        character = session.get(Character, retained["id"])
        assert int((character.sheet_json or {}).get("sanity")) == 45
