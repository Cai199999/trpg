"""P2 结局语义拆分：choice / choice_source / check_result / ending_outcome。"""

from __future__ import annotations

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def _sleeper_room() -> tuple[int, dict]:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "coc"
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


def _force_final(service: GameService, room_id: int, *, flags: list[str]) -> None:
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["resolved_nodes"] = ["kn_01", "kn_03", "kn_04"]
        state["flags"] = flags
        state.setdefault("node_beats", {})["kn_05"] = 3
        service.repo.update_state(session, room, state)


def _ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def test_explicit_choice_splits_check_result_and_ending_outcome() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_final(
        service,
        room_id,
        flags=["knows_william_source", "knows_ritual_mechanism", "knows_bell_timing"],
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.choice = "write_after_bell"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        payload = result["result"]
        assert payload["choice_id"] == "write_after_bell"
        assert payload["choice_source"] == "explicit"
        assert payload["ending_check_result"] == "failure"
        assert payload["ending_outcome"] == "success"
        assert payload["ending_outcome_source"] == "explicit_choice"
        state = dict(room.state_json or {})
        assert state["ending_choice_id"] == "write_after_bell"
        assert state["ending_choice_source"] == "explicit"
        assert state["ending_check_result"] == "failure"
        assert state["ending_outcome"] == "success"
        assert state["ending_outcome_source"] == "explicit_choice"
    finally:
        db.__exit__(None, None, None)
    reached = next(
        event
        for event in service.get_events(room_id)
        if event["type"] == "ending.reached"
    )
    body = reached["payload"]
    assert body["check_result"] == "failure"
    assert body["ending_outcome"] == "success"
    assert body["choice_id"] == "write_after_bell"
    assert body["choice_source"] == "explicit"
    assert body["ending_outcome_source"] == "explicit_choice"


def test_inferred_choice_records_inferred_source() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_final(
        service,
        room_id,
        flags=["knows_william_source", "knows_ritual_mechanism", "knows_bell_timing"],
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我割断钟绳，让最后一声不响"
        ctx.check_states = ["failure"]
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        payload = result["result"]
        assert payload["choice_id"] == "cut_rope"
        assert payload["choice_source"] == "inferred"
        assert payload["ending_check_result"] == "failure"
        assert payload["ending_outcome"] == "success"
        assert payload["ending_outcome_source"] == "inferred_choice"
    finally:
        db.__exit__(None, None, None)


def test_auto_default_records_auto_source_without_fake_choice_id() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    _force_final(service, room_id, flags=[])
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.choice = "__auto__"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        payload = result["result"]
        assert payload["choice"] == "__auto__"  # legacy 字段保留
        assert payload["choice_id"] is None
        assert payload["choice_source"] == "auto_default"
        assert payload["ending_check_result"] == "failure"
        assert payload["ending_outcome_source"] == "auto_default"
        state = dict(room.state_json or {})
        assert state["ending_choice"] == "__auto__"
        assert state["ending_choice_id"] is None
        assert state["ending_choice_source"] == "auto_default"
    finally:
        db.__exit__(None, None, None)


def test_normalize_generated_ending_conditions_prunes_unreachable_flags() -> None:
    from app.domain.story_graph import normalize_ending_conditions

    outline = {
        "key_nodes": [
            {
                "id": "kn_01",
                "links": [{"to": "kn_02"}],
                "flags_by_outcome": {"success": ["route_ally"]},
            },
            {"id": "kn_02", "links": []},
        ],
        "clues": [{"id": "clue_01"}],
        "conclusions": [
            {"id": "concl_1", "unlocks": {"flags": ["knows_oldcase"]}}
        ],
        "npcs": [{"id": "informant"}],
        "hook_events": [
            {
                "id": "hook_person",
                "field": "important_person",
                "flags": ["hook_person_endangered"],
            }
        ],
        "npc_trust_policy": {
            "behaviors": [{"id": "ally", "flags": ["npc_ally"]}]
        },
        "endings": [
            {
                "id": "ending_true",
                "choice": "seal",
                "condition": {
                    "all": [
                        "flag:knows_oldcase",
                        "flag:made_up_flag",
                        "clues>=1",
                    ]
                },
            },
            {
                "id": "ending_escape",
                "choice": "leave",
                "condition": "flag:leave_library",
                "keywords": ["离开"],
            },
            {
                "id": "ending_bond",
                "choice": "rescue",
                "condition": "flag:hook_rescued:important_person",
            },
            {
                "id": "ending_cost",
                "choice": "hold",
                "condition": None,
                "default": True,
            },
        ],
    }
    endings = {
        item["id"]: item
        for item in normalize_ending_conditions(
            outline, available_tools={"form_conclusion"}
        )
    }
    assert endings["ending_true"]["condition"] == {
        "all": ["flag:knows_oldcase", "clues>=1"]
    }
    assert endings["ending_escape"]["condition"] is None
    # 规则集没有 hook_action 时，救援 flag 无来源，条件被裁剪。
    assert endings["ending_bond"]["condition"] is None
    assert endings["ending_cost"]["condition"] is None


def test_normalize_generated_outline_adds_link_fallback_for_keyword_only_links() -> None:
    from app.domain.story_graph import normalize_generated_outline, select_next_link

    outline = {
        "key_nodes": [
            {
                "id": "kn_01",
                "links": [
                    {"to": "kn_02a", "keywords": ["钟楼", "钥匙"]},
                    {"to": "kn_02b", "keywords": ["老周"]},
                ],
            },
            {
                "id": "kn_02a",
                "links": [{"to": "kn_03", "keywords": ["钟楼", "回响"]}],
            },
            {"id": "kn_02b", "links": [{"to": "kn_03", "keywords": ["老周"]}]},
            {"id": "kn_03", "links": []},
        ],
        "endings": [{"id": "ending_failure", "guaranteed": True}],
    }
    normalized = normalize_generated_outline(outline)
    first = normalized["key_nodes"][0]["links"]
    assert sum(1 for link in first if link.get("fallback")) == 1
    single = normalized["key_nodes"][1]["links"][0]
    assert single.get("fallback") is True
    state = {"kn_01_resolved": True}
    assert select_next_link(
        normalized["key_nodes"][1], state, "failure", "我检查消防梯铁门"
    )["to"] == "kn_03"


def test_normalize_generated_outline_carries_required_facts_into_guidance() -> None:
    from app.domain.story_graph import normalize_generated_outline

    outline = {
        "key_nodes": [
            {
                "id": "kn_01",
                "required_facts": ["地下书库方向传来翻页声。", "登记册归还日期栏空白。"],
                "guidance": {"story": "先确认入口痕迹。", "standard": "检查现场。"},
                "links": [{"to": "kn_02", "keywords": ["地下"]}],
            },
            {"id": "kn_02", "links": []},
        ],
        "endings": [{"id": "end", "guaranteed": True}],
    }
    normalized = normalize_generated_outline(outline)
    node = normalized["key_nodes"][0]
    story = node["guidance"]["story"]
    assert "地下书库方向传来翻页声。" in story
    assert "登记册归还日期栏空白。" in story
    assert node["links"][0]["fallback"] is True
