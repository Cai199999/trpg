"""叙事理论控制信号：schema 校验、进度评估、上下文注入与偏差诊断。"""

from __future__ import annotations

import copy

from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.domain.narrative_signals import (
    NARRATIVE_SIGNALS_SCHEMA_VERSION,
    default_narrative_signals,
    evaluate_narrative_signals,
    validate_narrative_signals,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.openai_compat import build_system_prompt


def _signals() -> dict:
    return {
        "schema_version": NARRATIVE_SIGNALS_SCHEMA_VERSION,
        "story_arc": {"id": "rising", "label": "逐步升级"},
        "turning_points": [
            {"id": "hook", "label": "入场钩子", "position": 0.15},
            {"id": "mid", "label": "中点", "position": 0.5},
            {
                "id": "climax",
                "label": "高潮",
                "position": 0.85,
                "requires_flags": ["final_choice"],
            },
        ],
        "conflict": {
            "goal": "查明真相",
            "opposition": "隐瞒者",
            "stakes": "重要之人的安全",
        },
        "plot_functions": [{"id": "investigation"}, "resolution"],
    }


def test_default_signals_validate_and_evaluate() -> None:
    signals = default_narrative_signals(
        element_label="灯塔", mechanic_label="调查", duration_min=45
    )
    assert validate_narrative_signals(signals) == []
    assert signals["schema_version"] == NARRATIVE_SIGNALS_SCHEMA_VERSION
    assert signals["plot_functions"] == []

    bad = {"schema_version": "old", "turning_points": [{"position": 2}]}
    codes = {item["code"] for item in validate_narrative_signals(bad)}
    assert "signals.schema_version" in codes
    assert "signals.turning_point_position" in codes


def test_evaluate_signals_reports_progress_overdue_and_reached() -> None:
    run_sheet = {
        "key_nodes": [
            {"id": "n1"},
            {"id": "n2"},
            {"id": "n3"},
            {"id": "n4"},
        ]
    }
    state = {"resolved_nodes": ["n1", "n2"], "flags": []}
    result = evaluate_narrative_signals(_signals(), run_sheet, state)
    assert result["available"] is True
    assert result["progress"]["ratio"] == 0.5
    assert result["arc"]["current_phase"] == "development"
    by_id = {item["id"]: item for item in result["turning_points"]}
    assert by_id["hook"]["status"] == "overdue"
    assert by_id["mid"]["status"] == "current"
    assert by_id["climax"]["status"] == "upcoming"
    assert result["next_turning_point"]["id"] == "mid"
    assert any(
        item["code"] == "arc.turning_point_overdue"
        for item in result["deviations"]
    )
    # 条件满足或节点已解决时视为 reached。
    state2 = {
        "resolved_nodes": ["n1", "n2", "n3", "n4"],
        "flags": ["final_choice"],
    }
    result2 = evaluate_narrative_signals(_signals(), run_sheet, state2)
    assert all(
        item["status"] == "reached" for item in result2["turning_points"]
    )
    assert result2["arc"]["current_phase"] == "resolution"
    # 无信号时平滑降级。
    empty = evaluate_narrative_signals(None, run_sheet, state)
    assert empty["available"] is False


def test_signals_in_generated_story_context_and_prompt() -> None:
    generated = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="1.0.0",
        character_schema_version="1.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=11,
    )
    assert generated["narrative_signals"]["schema_version"] == (
        NARRATIVE_SIGNALS_SCHEMA_VERSION
    )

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
    with db_session() as session:
        room = session.get(Room, room_id)
        run_sheet = copy.deepcopy(dict(room.run_sheet_json or {}))
        run_sheet["narrative_signals"] = _signals()
        service.repo.update_run_sheet(session, room, run_sheet)
    service.start(room_id, profile_id=profile["id"])
    service.act(
        room_id,
        "我观察门厅地毯上的湿脚印，看看有没有回程。",
        profile_id=profile["id"],
    )
    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item for item in snapshots if item["payload"].get("entry_kind") == "action"
    )
    signals_state = action["payload"]["narrative_signals"]
    assert signals_state["available"] is True
    assert signals_state["progress"]["total_nodes"] == 5

    with db_session() as session:
        room = session.get(Room, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        rc = service.repo.get_room_character_for_member(session, room.id, member.id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        context = service.context_service.build(
            session,
            room,
            "action",
            "我继续查看",
            ruleset=ruleset,
            pack=pack,
            phase="narrate",
            actor_character=rc,
            viewer_profile_id=profile["id"],
        )
    assert context["narrative_signals"]["available"] is True
    prompt = build_system_prompt(context)
    assert "【叙事信号" in prompt
    assert "允许生成新情节" in prompt
    assert "玩家行动优先" in prompt


def test_diagnosis_reports_narrative_signal_deviations() -> None:
    payloads = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "investigate",
                "routing_decision": {"source": "no_resolution"},
                "narrative_signals": {
                    "available": True,
                    "deviations": [
                        {
                            "code": "arc.turning_point_overdue",
                            "severity": "warning",
                            "detail": "转折点未兑现",
                        }
                    ],
                },
            }
        }
    ]
    report = diagnose_snapshots(payloads, room_id=1, ruleset_mode="coc")
    assert any(
        finding["code"] == "arc.turning_point_overdue"
        for finding in report["findings"]
    )
    assert report["metrics"]["narrative_signal_deviation_codes"] == {
        "arc.turning_point_overdue": 1
    }
