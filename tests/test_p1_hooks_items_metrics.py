"""P1 批次：延迟钩子时钟、道具露脸上下文、钩子/道具确定性指标。"""

from __future__ import annotations

import copy

from support import inline_character
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import hook_lifecycle_report
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import build_system_prompt
from app.rulesets.custom_d100.v1 import CustomD100V1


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


def test_custom_initial_state_initializes_world_clock() -> None:
    state = CustomD100V1().initial_state({"key_nodes": [{"id": "kn_01"}]})
    assert state["world_clock_min"] == 0
    assert state["clock_min"] == 0


def test_hook_followup_fires_by_clock_min_when_world_clock_not_ticking() -> None:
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
        state = copy.deepcopy(dict(room.state_json or {}))
        state["world_clock_min"] = 0
        state["clock_min"] = 0
        hook = next(
            item
            for item in ctx.run_sheet.get("hook_events") or []
            if isinstance(item, dict) and item.get("followup")
        )
        trigger_node = str(
            (hook.get("node_ids") or [hook.get("node_id")])[0]
        )
        service.tools._trigger_hook_events(ctx, trigger_node, state)
        pending = [
            item for item in state.get("hook_pending") or []
            if item.get("due_world_clock_min") is not None
        ]
        assert pending
        state["clock_min"] = max(
            int(item["due_world_clock_min"]) for item in pending
        )
        fired = service._process_hook_followups(
            session,
            room,
            member,
            ctx.room_character,
            state,
            scene_id="main",
            visibility="table",
            turn_id="test-hook-clock",
        )
    finally:
        db.__exit__(None, None, None)
    assert fired
    assert any(item.get("event_id") for item in fired)
    assert "hook_person_in_danger" in (state.get("flags") or [])
    assert (
        state.get("hook_status", {}).get("hook_generated_person")
        in {"escalated", "active"}
    )


def test_item_created_event_carries_turn_id_for_narration_context() -> None:
    room_id, profile = _generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    db = db_session()
    session = db.__enter__()
    try:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(
            session, room, member, ruleset, pack, turn_id="turn-item-test"
        )
        result = service.tools._handle_grant_item(
            ctx,
            {
                "name": "旧怀表",
                "description": "表盖内侧刻着一行字。",
                "item_type": "session_item",
                "target_container": "personal",
                "uses": 1,
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["item"]["name"] == "旧怀表"
    events = service.get_events(room_id)
    created = [event for event in events if event["type"] == "item.created"]
    assert created
    assert created[-1]["payload"]["turn_id"] == "turn-item-test"


def test_narrate_prompt_requires_new_items_to_appear_diegetically() -> None:
    prompt = build_system_prompt(
        {
            "phase": "narrate",
            "new_items": [
                {"name": "镇静剂", "description": "一支旧注射剂。"},
            ],
            "ruleset": {"id": "custom_d100", "tool_catalog": []},
        }
    )
    assert "本轮新获得的物品（镇静剂）" in prompt
    assert "不要只在系统背包里多出一件物品" in prompt


def test_hook_lifecycle_report_counts_rates() -> None:
    events = [
        {"type": "character.hook"},
        {"type": "character.hook"},
        {"type": "character.hook.followup"},
        {"type": "character.hook.resolved"},
    ]
    report = hook_lifecycle_report(events)
    assert report["hooks_triggered"] == 2
    assert report["hooks_followed_up"] == 1
    assert report["hooks_resolved"] == 1
    assert report["followup_rate"] == 0.5
    assert report["resolution_rate"] == 0.5


def test_custom_ruleset_can_use_granted_item_via_item_api() -> None:
    room_id, profile = _generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    db = db_session()
    session = db.__enter__()
    try:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(
            session, room, member, ruleset, pack, turn_id="turn-use-test"
        )
        granted = service.tools._handle_grant_item(
            ctx,
            {
                "name": "镇静剂",
                "description": "能让发抖的手暂时停下来。",
                "item_type": "session_item",
                "target_container": "personal",
                "uses": 1,
                "effects": [{"path": "derived.san", "op": "add", "value_expr": "1d3"}],
            },
        )
    finally:
        db.__exit__(None, None, None)
    result = service.use_item(room_id, profile["id"], granted["item"]["id"])
    assert result["item"]["uses_remaining"] == 0
    assert result["item"]["status"] == "consumed"
    events = [event for event in service.get_events(room_id) if event["type"] == "item.used"]
    assert events and events[-1]["payload"]["item_name"] == "镇静剂"


def test_narrate_prompt_requires_due_hook_followup_to_be_dramatized() -> None:
    prompt = build_system_prompt(
        {
            "phase": "narrate",
            "hook_followups": [
                {
                    "event_id": "hook_generated_person",
                    "field": "important_person",
                    "value": "失踪的守塔人",
                    "text": "你听见「失踪的守塔人」的声音从背后传来。",
                }
            ],
            "ruleset": {"id": "custom_d100", "tool_catalog": []},
        }
    )
    assert "本轮开场已结算角色钩子的延迟后果" in prompt
    assert "失踪的守塔人" in prompt
    assert "不能忽略" in prompt
