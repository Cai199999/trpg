"""P0/P1/P2 回归：结局文本、无效回合、时钟、线索来源、结局选择与诊断告警。"""

from __future__ import annotations

import copy
import time
from datetime import timedelta

from sqlalchemy import delete, select

from app.application.ai_player_service import AIPlayerWorker  # noqa: F401
from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.story_graph import select_ending
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    Character,
    Event,
    Room,
    RoomActionLock,
    RoomCharacter,
    utcnow,
)
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.mock import MockLLMClient


class QuotaLLM:
    def respond(self, context: dict) -> LLMResult:
        raise RuntimeError(
            "Client error '402 Payment Required' for url "
            "'https://api.deepseek.com/v1/chat/completions'"
        )


def _coc_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )


def _sleeper_room() -> tuple[int, dict]:
    profile = _coc_profile()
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


def _thirteenth_room() -> tuple[int, dict]:
    profile = _coc_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def _ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def test_ending_narration_has_no_redaction_placeholders() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    service = GameService()
    text, _hint, issues = service._postprocess_narration(
        "钟绳断了。维尔太太在门边停下，墙上“艾德蒙·维尔”的最后一笔始终没有落下。",
        run_sheet=module.data,
        secret_line="",
        ending_meta={"id": "ending_cut", "summary": "钟声没有响起。"},
        scene_pressure="normal",
        blocked_terms={"维尔太太": "某人", "艾德蒙·维尔": "某人"},
    )
    assert "维尔太太" in text
    assert "艾德蒙·维尔" in text
    assert "……" not in text
    assert "某人" not in text
    assert not issues


def test_quota_invalid_turn_does_not_advance_clock_time_or_events() -> None:
    service = GameService(llm=MockLLMClient())
    created = service.create_session()
    started = service.start(created.session_id)
    before_state = {
        "clock_min": started.state["clock_min"],
        "world_clock_min": started.state["world_clock_min"],
        "turn_count": started.state.get("turn_count", 0),
    }
    events_before = service.get_events(created.session_id)
    service.llm = QuotaLLM()
    view = service.act(created.session_id, "我调查钟楼的旧档案")
    assert view.state["clock_min"] == before_state["clock_min"]
    assert view.state["world_clock_min"] == before_state["world_clock_min"]
    assert view.state.get("turn_count", 0) == before_state["turn_count"]
    events_after = service.get_events(created.session_id)
    new_events = events_after[len(events_before) :]
    assert any(event["type"] == "turn.invalid" for event in new_events)
    assert any(event["type"] == "llm.fallback" for event in new_events)
    assert not any(event["type"] == "action.declared" for event in new_events)
    # 恢复模型后同一行动可正常重试，且只保留一次 action.declared。
    service.llm = MockLLMClient()
    replayed = service.act(created.session_id, "我调查钟楼的旧档案")
    assert replayed.state["clock_min"] == before_state["clock_min"] + 1
    all_events = service.get_events(created.session_id)
    assert sum(1 for event in all_events if event["type"] == "action.declared") == 1


def test_world_clock_save_is_monotonic_and_never_null() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min", 0)) == 0
        state = dict(room.state_json or {})
        state["world_clock_min"] = 5
        state["world_clock_last_tick_at"] = 100.0
        service.repo.update_state(session, room, state)
    with db_session() as session:
        room = session.get(Room, room_id)
        stale = copy.deepcopy(room.state_json or {})
        stale["world_clock_min"] = 5
    # 模拟后台 worker 已将世界时钟推进到 8，随后行动用旧快照回写。
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 8
        state["world_clock_last_tick_at"] = 200.0
        service.repo.update_state(session, room, state)
    with db_session() as session:
        room = session.get(Room, room_id)
        service._save_scope_state(session, room, "main", stale)
    with db_session() as session:
        state = dict((session.get(Room, room_id).state_json or {}))
        assert state["world_clock_min"] == 8
        assert state["world_clock_last_tick_at"] == 200.0


def test_world_clock_worker_skips_room_with_active_action_lock() -> None:
    from app.application.world_clock_service import WorldClockWorker

    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["world_clock_min"] = 1
        state["world_clock_last_tick_at"] = 0
        service.repo.update_state(session, room, state)
        session.add(
            RoomActionLock(
                room_id=room_id,
                owner="test",
                expires_at=utcnow() + timedelta(seconds=120),
                acquired_at=utcnow(),
            )
        )
    worker = WorldClockWorker(tick_seconds=0.001, minutes_per_tick=1)
    worker.run_once()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min")) == 1
        session.execute(delete(RoomActionLock).where(RoomActionLock.room_id == room_id))
    worker.run_once()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert int((room.state_json or {}).get("world_clock_min")) == 2


def test_thirteenth_bell_ending_trigger_and_fallback() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_thirteenth_bell")
    )
    cut_state = {"flags": ["cut_rope"]}
    leave = select_ending(
        module.data,
        cut_state,
        "success",
        "我最后看了一眼钟腹里的名字，决定转身离开盐沼镇",
    )
    assert leave is not None and leave["id"] == "ending_escape"
    bell = select_ending(module.data, {}, "success", "我回应钟声")
    assert bell is not None and bell["id"] == "ending_bell"
    blocked_bell = select_ending(module.data, cut_state, "success", "我回应钟声")
    assert blocked_bell is not None and blocked_bell["id"] != "ending_bell"
    forgotten = select_ending(module.data, {}, "failure", "")
    assert forgotten is not None and forgotten["id"] == "ending_forgotten"
    cost = select_ending(module.data, {}, "success", "")
    assert cost is not None and cost["id"] == "ending_cost"


def test_clue_05_requires_matching_action_and_logs_rejection() -> None:
    room_id, profile = _thirteenth_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["resolved_nodes"] = ["kn_01", "kn_02", "kn_03", "kn_04"]
        service.repo.update_state(session, room, state)
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我最后看了一眼钟腹里的名字，决定转身离开盐沼镇"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "success"}
        )
        assert result["ok"] is True, result
        state = dict(room.state_json or {})
        assert "clue_05" not in (state.get("clues") or [])
    finally:
        db.__exit__(None, None, None)
    events = service.get_events(room_id)
    rejected = [e for e in events if e["type"] == "clue.source_rejected"]
    assert any(e["payload"].get("clue_id") == "clue_05" for e in rejected)

    # 行动涉及钟锤时才允许获得 clue_05。
    room2, profile2 = _thirteenth_room()
    service2 = GameService()
    service2.start(room2, profile_id=profile2["id"])
    with db_session() as session:
        room = session.get(Room, room2)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["resolved_nodes"] = ["kn_01", "kn_02", "kn_03", "kn_04"]
        service2.repo.update_state(session, room, state)
    ctx2, room2row, db2 = _ctx(service2, room2, profile2["id"])
    try:
        ctx2.action = "我查看钟锤上刻着的守夜人的名字"
        result = service2.tools.execute(
            ctx2, "resolve_node", {"node_id": "kn_05", "outcome": "success"}
        )
        assert result["ok"] is True, result
        state = dict(room2row.state_json or {})
        assert "clue_05" in (state.get("clues") or [])
    finally:
        db2.__exit__(None, None, None)


def test_clue_04_phrase_is_normalized_consistently() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    clue04 = next(c for c in module.data["clues"] if c["id"] == "clue_04")
    assert "把名字还给我" in clue04["text"]
    normalized = GameService._normalize_known_phrases(
        "录音里的声音说：把名字还给钟。", module.data
    )
    assert "把名字还给我" in normalized
    assert "把名字还给钟" not in normalized
    service = GameService()
    text, _hint, _issues = service._postprocess_narration(
        "另一个声音说把名字还给钟。",
        run_sheet=module.data,
        secret_line="",
        ending_meta=None,
        scene_pressure="normal",
    )
    assert "把名字还给我" in text
    assert "把名字还给钟" not in text


def test_hook_sanity_loss_writes_state_changed_log() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        state = dict(room.state_json or {})
        service.tools._apply_hook_consequences(
            ctx, {"id": "hook_test", "san_loss": "1d2"}, state
        )
    finally:
        db.__exit__(None, None, None)
    events = service.get_events(room_id)
    costs = [
        e
        for e in events
        if e["type"] == "state.changed"
        and (e.get("payload") or {}).get("reason") == "hook_cost"
        and (e.get("payload") or {}).get("field") == "sanity"
    ]
    assert costs
    payload = costs[-1]["payload"]
    assert payload["before"] > payload["after"]
    assert payload["hook_event_id"] == "hook_test"


def test_ending_outcome_is_separate_from_check_result() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        state["resolved_nodes"] = ["kn_01", "kn_03", "kn_04"]
        state["flags"] = [
            "knows_william_source",
            "knows_ritual_mechanism",
            "knows_bell_timing",
        ]
        state.setdefault("node_beats", {})["kn_05"] = 3
        service.repo.update_state(session, room, state)
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.check_states = ["failure"]
        ctx.choice = "write_after_bell"
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_05", "outcome": "pending"}
        )
        assert result["ok"] is True, result
        assert result["result"]["ending_id"] == "ending_seal"
        assert result["result"]["ending_outcome"] == "success"
        assert result["result"]["ending_check_result"] == "failure"
        state = dict(room.state_json or {})
        assert state["ending_outcome"] == "success"
        assert state["ending_check_result"] == "failure"
    finally:
        db.__exit__(None, None, None)
    events = service.get_events(room_id)
    reached = next(e for e in events if e["type"] == "ending.reached")
    assert reached["payload"]["check_result"] == "failure"
    assert reached["payload"]["ending_outcome"] == "success"


def test_diagnosis_alerts_invalid_turn_clock_and_clue_source() -> None:
    snapshot = {
        "payload": {
            "turn_id": "t1",
            "entry_kind": "action",
            "intent_label": "investigate",
            "routing_decision": {"source": "no_resolution"},
            "rag_recalled_items": [],
            "tool_calls": [],
            "progress": {"status": "fallback"},
            "extra": {"fallback": True},
        }
    }
    events = [
        {"seq": 1, "type": "state.changed", "payload": {"field": "world_clock_min", "before": 0, "after": 1}},
        {"seq": 2, "type": "state.changed", "payload": {"field": "world_clock_min", "before": 1, "after": 11}},
        {"seq": 3, "type": "state.changed", "payload": {"field": "world_clock_min", "before": 5, "after": 4}},
        {"seq": 4, "type": "state.changed", "payload": {"field": "world_clock_min", "before": 7, "after": 8}},
        {"seq": 5, "type": "clue.source_rejected", "payload": {"clue_id": "clue_05", "reason": "不匹配", "turn_id": "t2"}},
    ]
    report = diagnose_snapshots(
        [snapshot],
        events=events,
        room_state={"world_clock_min": None},
    )
    codes = {finding["code"] for finding in report["findings"]}
    assert "turn.invalid" in codes
    assert "clock.jump" in codes
    assert "clock.non_monotonic" in codes
    assert "clock.discontinuity" in codes
    assert "clock.missing" in codes
    assert "clue.source_mismatch" in codes


def test_kn_02_mirror_branch_clue_and_transition() -> None:
    room_id, profile = _sleeper_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_02"
        state["resolved_nodes"] = ["kn_01"]
        service.repo.update_state(session, room, state)
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        ctx.action = "我查看镜厅里的倒影和那面没有翻过去的镜子"
        first = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_02", "outcome": "success"}
        )
        assert first["ok"] is True, first
        state = dict(room.state_json or {})
        assert "clue_02" in (state.get("clues") or [])
        second = service.tools.execute(
            ctx, "resolve_node", {"node_id": "kn_02", "outcome": "success"}
        )
        assert second["ok"] is True, second
        state = dict(room.state_json or {})
        assert state["current_node_id"] == "kn_04"
    finally:
        db.__exit__(None, None, None)


def test_undiscovered_clue_leak_guard_detects_and_redacts() -> None:
    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    state = {"clues": ["clue_01", "clue_03"]}
    narration = (
        "玛拉把手电往袖口里掩了掩，声音压得几乎听不见："
        "夜里她见过维尔太太自己拿钥匙开塔楼的门，脚步轻得像怕惊动谁。"
    )
    terms, clue_ids = GameService._undiscovered_clue_leak_terms(
        narration, module.data, state
    )
    assert "clue_06" in clue_ids
    assert "钥匙" in terms
    assert "塔楼的门" in terms
    redacted = GameService._redact_undiscovered_clue_terms(
        narration, terms, module.data, {}
    )
    assert "钥匙" not in redacted
    assert "塔楼的门" not in redacted
    # 已获得线索不再被视为泄露。
    _, known_ids = GameService._undiscovered_clue_leak_terms(
        narration, module.data, {"clues": ["clue_01", "clue_03", "clue_06"]}
    )
    assert "clue_06" not in known_ids


def test_kn_01_mirror_branch_is_reachable_from_first_node() -> None:
    from app.domain.story_graph import select_next_link

    module = (
        ContentPackLoader().get("core_coc7e", "1.0.0").module("the_sleepless_castle")
    )
    node = next(item for item in module.data["key_nodes"] if item["id"] == "kn_01")
    state = {"resolved_nodes": ["kn_01"], "flags": ["saw_wet_tracks"]}
    link = select_next_link(
        node,
        state,
        "success",
        "我穿过镜厅，检查那一排镜子有没有照出倒影",
    )
    assert link is not None
    assert link["to"] == "kn_02"
    # 明确去地窖的行动仍走 kn_03。
    link_cellar = select_next_link(
        node, state, "success", "我顺着侧廊的泥水去地窖查看脚印"
    )
    assert link_cellar is not None
    assert link_cellar["to"] == "kn_03"
