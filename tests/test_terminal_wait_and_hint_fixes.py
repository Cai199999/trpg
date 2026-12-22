"""终局等待回合信息增量、选项去重与玩家可见提示模板修复。"""

from __future__ import annotations

from support import inline_character
from app.application.game_service import GameService
from app.application.guide_policy import render_guidance_action
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import room_report
from app.application.story_generator_service import StoryGeneratorService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import build_system_prompt


def _generated_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character=inline_character(),
        )
    )
    return room_id, profile


def _force_finale(service: GameService, room_id: int) -> str:
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
        finale = next(
            node for node in run_sheet["key_nodes"] if not node.get("links")
        )
        state = dict(room.state_json or {})
        state["current_node_id"] = finale["id"]
        state["resolved_nodes"] = [
            node["id"]
            for node in run_sheet["key_nodes"]
            if node["id"] != finale["id"]
        ]
        state["clues"] = [clue["id"] for clue in run_sheet["clues"]]
        state["node_beats"] = {finale["id"]: int(finale.get("beats_required") or 1)}
        service.repo.update_state(session, room, state)
    return str(finale["id"])


def _resolve(service: GameService, room_id: int, profile_id: int, node_id: str):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    ctx.check_states = []
    result = service.tools.execute(
        ctx, "resolve_node", {"node_id": node_id, "outcome": "success"}
    )
    db.__exit__(None, None, None)
    return result


def test_terminal_wait_gives_delta_and_stops_repeating_full_options() -> None:
    room_id, profile = _generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    finale_id = _force_finale(service, room_id)

    first = _resolve(service, room_id, profile["id"], finale_id)
    assert first["ok"] is True
    first_payload = first["result"]
    assert first_payload["needs_choice"] is True
    assert first_payload["ending_choices"]
    assert first_payload["terminal_wait"]["options_changed"] is True
    assert first_payload["wait_index"] == 1

    second = _resolve(service, room_id, profile["id"], finale_id)
    assert second["ok"] is True
    second_payload = second["result"]
    assert second_payload["needs_choice"] is True
    assert second_payload["ending_choices"] == []
    assert second_payload["terminal_wait"]["options_changed"] is False
    assert second_payload["wait_index"] == 2
    assert any(
        item.get("kind") == "time_pressure"
        for item in second_payload["terminal_wait"]["new_info"]
    )
    assert second_payload["consequence"]["kind"] == "time_pressure"
    assert second_payload["ending_choices_available"]

    events = [
        event
        for event in service.get_events(room_id)
        if event["type"] == "node.choice_required"
    ]
    assert len(events) == 2
    assert events[0]["payload"]["ending_choices"]
    assert events[1]["payload"]["ending_choices"] == []
    assert events[1]["payload"]["ending_choices_summary"]["available"]

    report = room_report(room_id)
    wait_metrics = report["observed"]["terminal_wait"]
    assert wait_metrics["events"] == 2
    assert wait_metrics["repeated_full_option_events"] == 0
    assert wait_metrics["empty_wait_events"] == 0


def test_generated_guidance_hint_is_concrete_not_capability_template() -> None:
    sheet = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=3,
    )
    for node in sheet["key_nodes"]:
        standard = str((node.get("guidance") or {}).get("standard") or "")
        assert standard.strip()
        assert "能力推进" not in standard
        assert "需要调查" not in standard
    assert render_guidance_action("info", "先确认入口处留下的痕迹。") == (
        "先确认入口处留下的痕迹。"
    )


def test_narrate_prompt_uses_terminal_wait_delta_without_option_menu() -> None:
    prompt = build_system_prompt(
        {
            "phase": "narrate",
            "ending_choice_required": True,
            "terminal_wait": {
                "wait_index": 2,
                "consequence": {
                    "narrative_hint": "潮水又上涨了一截，写出新的危险变化。"
                },
            },
            "ruleset": {
                "id": "custom_d100",
                "tool_catalog": [],
            },
        }
    )
    assert "第 2 次等待抉择" in prompt
    assert "不要重复罗列全部终局选项" in prompt
    assert "潮水又上涨了一截" in prompt


def test_custom_ruleset_dedupes_multiple_public_check_calls() -> None:
    room_id, profile = _generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    db = db_session()
    session = db.__enter__()
    try:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(session, room, member, ruleset, pack)
        kept = service._dedupe_check_calls(
            [
                {"tool": "check_skill", "args": {"skill": "investigation", "dc": 55}},
                {"tool": "check_skill", "args": {"skill": "sanity", "dc": 55}},
                {"tool": "resolve_node", "args": {"node_id": "kn_01"}},
            ],
            ctx,
        )
    finally:
        db.__exit__(None, None, None)
    assert len(kept) == 2
    assert kept[0]["tool"] == "check_skill"
    assert kept[0]["args"]["skill"] == "investigation"
    assert kept[1]["tool"] == "resolve_node"
