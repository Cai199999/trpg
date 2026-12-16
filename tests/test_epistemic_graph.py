from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.infrastructure.db.session import db_session


def _run_tool(
    service: GameService, session_id: int, tool: str, args: dict[str, Any]
) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def _coc_room() -> tuple[int, dict]:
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
    return room_id, profile


def test_conclusion_requires_independent_evidence() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    # 只有一条线索：证据不足。
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["clues"] = ["clue_01"]
        service.repo.update_state(session, room, state)
    one = _run_tool(
        service,
        room_id,
        "form_conclusion",
        {"conclusion_id": "concl_william_source", "evidence_clue_ids": ["clue_01"]},
    )
    assert one["ok"] is True
    assert one["result"]["status"] == "insufficient"

    # 两条来自同一来源组：仍不足。
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["clues"] = ["clue_01", "clue_03"]
        service.repo.update_state(session, room, state)
    same_group = _run_tool(
        service,
        room_id,
        "form_conclusion",
        {
            "conclusion_id": "concl_william_source",
            "evidence_clue_ids": ["clue_01", "clue_03"],
        },
    )
    assert same_group["result"]["status"] == "insufficient"
    assert same_group["result"].get("need_groups") == 1

    # 两条独立来源：形成结论。
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["clues"] = ["clue_01", "clue_02"]
        service.repo.update_state(session, room, state)
    formed = _run_tool(
        service,
        room_id,
        "form_conclusion",
        {
            "conclusion_id": "concl_william_source",
            "evidence_clue_ids": ["clue_01", "clue_02"],
            "reasoning": "脚印和镜中倒影都指向威廉。",
        },
    )
    assert formed["result"]["status"] == "formed"
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert "concl_william_source" in (state.get("conclusions") or {})
        assert "knows_william_source" in (state.get("flags") or [])


def test_bell_timing_conclusion_requires_both_sources() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["clues"] = ["clue_08", "clue_09"]
        service.repo.update_state(session, room, state)

    formed = _run_tool(
        service,
        room_id,
        "form_conclusion",
        {
            "conclusion_id": "concl_bell_timing",
            "evidence_clue_ids": ["clue_08", "clue_09"],
            "reasoning": "残页说钟声前落笔会降临，钟腹说钟声后名字只是名字。",
        },
    )
    assert formed["ok"] is True
    assert formed["result"]["status"] == "formed"
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert "concl_bell_timing" in (state.get("conclusions") or {})
        assert "knows_bell_timing" in (state.get("flags") or [])


def test_bell_timing_conclusion_has_testimony_fallback() -> None:
    """不交卢卡斯的残页时，钟腹铭文 + 维尔太太的记忆仍能形成结论。"""
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["clues"] = ["clue_09", "clue_11"]
        service.repo.update_state(session, room, state)

    formed = _run_tool(
        service,
        room_id,
        "form_conclusion",
        {
            "conclusion_id": "concl_bell_timing",
            "evidence_clue_ids": ["clue_09", "clue_11"],
            "reasoning": "钟腹旧刻和维尔太太记得的话都说明钟声尽后名字只是名字。",
        },
    )
    assert formed["ok"] is True
    assert formed["result"]["status"] == "formed"
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert "knows_bell_timing" in (state.get("flags") or [])


def test_reward_clue_is_not_auto_granted() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_03"
        service.repo.update_state(session, room, state)
    discovered = _run_tool(
        service, room_id, "discover_clue", {"clue_id": "clue_07"}
    )
    assert discovered["ok"] is True
    assert discovered["result"]["clue"]["tier"] == "reward"


def test_generated_story_has_three_clue_conclusions() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["cosmic_horror", "dark", "investigation"],
        difficulty="standard",
        duration_min=45,
        seed=11,
    )
    clues = {item["id"]: item for item in generated["clues"]}
    assert generated["conclusions"]
    for conclusion in generated["conclusions"]:
        # P2 新增的红鲱鱼结论只记录误导说法，不要求跨 3 条核心证据；
        # 真/协助者等核心结论仍必须 >=3 条证据且覆盖 >=2 个来源组。
        if conclusion.get("red_herring"):
            continue
        pool = conclusion["evidence_pool"]
        assert len(pool) >= 3
        groups = {clues[item]["source_group"] for item in pool}
        assert len(groups) >= 2
    assert any(item.get("red_herring") for item in generated["conclusions"])


def test_flywheel_epistemic_metrics() -> None:
    from app.application.flywheel_service import aggregate, summarize_room

    run_sheet = {
        "key_nodes": [],
        "clues": [
            {"id": "c1", "tier": "core", "source_group": "physical"},
            {"id": "c2", "tier": "core", "source_group": "document"},
            {"id": "c3", "tier": "reward", "source_group": "testimony"},
        ],
        "conclusions": [{"id": "x"}, {"id": "y"}],
    }
    state = {
        "clues": ["c1"],
        "conclusions": {"x": {"evidence": ["c1", "c2"]}},
        "ending_id": "ending_test",
    }
    events = [
        {"type": "conclusion.formed", "payload": {}},
        {"type": "conclusion.rejected", "payload": {}},
    ]
    row = summarize_room(
        {"room_id": 1, "completed": True, "turns": 3},
        snapshots=[],
        events=events,
        state=state,
        run_sheet=run_sheet,
    )
    assert row["core_clue_acquisition_rate"] == 0.5
    assert row["conclusion_formation_rate"] == 0.5
    assert row["evidence_independence_rate"] == 1.0
    assert row["reasoning_hit_rate"] == 0.5
    summary = aggregate([row])
    assert summary["ending_distribution"] == {"ending_test": 1}
    assert summary["deadlock_rate"] == 0.0
