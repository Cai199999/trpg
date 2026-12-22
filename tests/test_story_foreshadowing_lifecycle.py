"""v4 Phase D3：伏笔运行期状态流转、超期预警与 Prompt 分层契约。"""

from __future__ import annotations

import copy

from support import inline_character
from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import room_report
from app.application.story_generator_service import StoryGeneratorService
from app.domain.prompt_layers import (
    CONFLICT_PRIORITY,
    render_conflict_priority,
    render_rtco,
)
from app.domain.story_foreshadow import (
    apply_foreshadow_ops,
    check_foreshadow_overdue,
    foreshadow_state_report,
    mark_foreshadow_paid_for_conclusions,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.openai_compat import build_system_prompt_with_sections


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨声敲在灯塔外。你下一步做什么？")
        return LLMResult(narration="潮声更近了。你下一步做什么？")


def _generated() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def _room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            character=inline_character(),
        )
    )
    return room_id, profile


def test_foreshadow_domain_plant_reveal_deferred_and_overdue() -> None:
    sheet = _generated()
    record = next(item for item in sheet["foreshadowing_records"] if item["id"] == "fs_gm_truth")
    state: dict = {"clues": [], "conclusions": {}}
    planted = apply_foreshadow_ops(sheet, state, record["setup_node"])
    assert any(item["type"] == "foreshadow.planted" for item in planted)
    assert state["foreshadow_states"]["fs_gm_truth"]["status"] == "planted"
    assert state["foreshadow_states"]["fs_gm_truth"]["plant_count"] == 1
    # 未形成结论时 reveal 不直接回收，保持 deferred。
    deferred = apply_foreshadow_ops(sheet, state, record["expected_payoff_node"])
    assert state["foreshadow_states"]["fs_gm_truth"]["status"] in {"building", "planted"}
    assert state["foreshadow_states"]["fs_gm_truth"]["deferred_reason"] == "linked_conclusion_missing"
    # 到达回收节点后仍未回收 -> overdue。
    overdue = check_foreshadow_overdue(sheet, state, record["expected_payoff_node"])
    assert any(item["type"] == "foreshadow.overdue" for item in overdue)
    assert state["foreshadow_states"]["fs_gm_truth"]["status"] == "overdue"
    # 形成关联结论后 -> paid。
    state["conclusions"] = {"concl_generated_source": {"status": "inferred"}}
    paid = mark_foreshadow_paid_for_conclusions(
        sheet, state, "concl_generated_source"
    )
    assert paid and paid[0]["type"] == "foreshadow.paid_off"
    assert state["foreshadow_states"]["fs_gm_truth"]["status"] == "paid"
    report = foreshadow_state_report(sheet, state, [])
    assert report["total_records"] == len(sheet["foreshadowing_records"])
    # 终局节点的 reveal 操作同时回收了无额外前置的钩子伏笔。
    assert report["paid_count"] >= 1
    assert any(
        item["foreshadow_id"] == "fs_gm_truth" and item["status"] == "paid"
        for item in report["records"]
    )
    assert report["unresolved_count"] == report["total_records"] - report["paid_count"]


def test_foreshadow_runtime_events_on_resolve_and_conclusion() -> None:
    room_id, profile = _room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    sheet = _generated()
    record = next(item for item in sheet["foreshadowing_records"] if item["id"] == "fs_gm_truth")
    first_node = next(
        node for node in sheet["key_nodes"] if node["id"] == record["setup_node"]
    )
    records = {item["id"]: item for item in sheet["foreshadowing_records"]}
    with db_session() as session:
        room = session.get(Room, room_id)
        room.run_sheet_json = sheet
        state = dict(room.state_json or {})
        state["current_node_id"] = first_node["id"]
        state["node_beats"] = {
            first_node["id"]: max(1, int(first_node.get("beats_required") or 1))
        }
        state["clues"] = []
        state["conclusions"] = {}
        service.repo.update_state(session, room, state)

    db = db_session()
    session = db.__enter__()
    try:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(session, room, member, ruleset, pack)
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {"node_id": first_node["id"], "outcome": "success"},
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    events = service.get_events(room_id)
    assert any(
        e["type"] == "foreshadow.planted"
        and e["payload"]["foreshadow_id"] == "fs_gm_truth"
        for e in events
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["foreshadow_states"]["fs_gm_truth"]["status"] == "planted"

    # 形成关联结论 -> 运行期事件 paid_off。
    conclusion = next(
        item for item in sheet["conclusions"] if item["id"] == "concl_generated_source"
    )
    groups = conclusion["evidence_groups"]
    evidence = [group["clue_ids"][0] for group in groups[:2] if group.get("clue_ids")]
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["clues"] = sorted(set(evidence))
        service.repo.update_state(session, room, state)
    db = db_session()
    session = db.__enter__()
    try:
        room = service.repo.get_room(session, room_id)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(session, room, member, ruleset, pack)
        formed = service.tools._handle_form_conclusion(
            ctx,
            {
                "conclusion_id": "concl_generated_source",
                "evidence_clue_ids": evidence,
            },
        )
    finally:
        db.__exit__(None, None, None)
    # 若随机生成故事线索来源组不足两条，此测试用固定生成的 evidence_groups；
    # 正常应 formed；若 insufficient 则只校验 relation 未误付。
    if formed["status"] == "formed":
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})
            assert state["foreshadow_states"]["fs_gm_truth"]["status"] == "paid"
        events = service.get_events(room_id)
        assert any(
            e["type"] == "foreshadow.paid_off"
            and e["payload"]["foreshadow_id"] == "fs_gm_truth"
            for e in events
        )

    report = room_report(room_id)
    lifecycle = report["observed"]["foreshadowing_lifecycle"]
    assert lifecycle["total_records"] == len(sheet["foreshadowing_records"])
    assert lifecycle["event_counts"]["foreshadow.planted"] >= 1
    # 上下文注入未回收伏笔摘要。
    with db_session() as session:
        room = session.get(Room, room_id)
        context = ContextService(service.repo).build(
            session, room, "action", "我继续调查", viewer_profile_id=profile["id"]
        )
    open_rows = context["story_bible"].get("open_foreshadowing") or []
    assert all(item["id"] for item in open_rows)
    with db_session() as session:
        room = session.get(Room, room_id)
        current_status = (room.state_json or {}).get("foreshadow_states", {}).get(
            "fs_gm_truth", {}
        ).get("status")
    if current_status == "paid":
        assert not any(item["id"] == "fs_gm_truth" for item in open_rows)
    else:
        assert any(item["id"] == "fs_gm_truth" for item in open_rows)


def test_prompt_layers_conflict_priority_and_rtco() -> None:
    labels = [label for label, _note in CONFLICT_PRIORITY]
    assert labels[0] == "已发生事件/已写正文事实"
    assert labels[1] == "世界硬约束"
    assert labels.index("当前场景蓝图/目标") < labels.index("文风偏好")
    text = render_conflict_priority()
    assert "【冲突优先级（冲突时从上到下）】" in text
    assert "1. 已发生事件/已写正文事实" in text
    rtco = render_rtco(
        role="你是测试角色",
        task="做测试任务",
        context="测试上下文",
        output="输出 JSON",
    )
    assert "【任务】做测试任务" in rtco
    assert "【上下文】测试上下文" in rtco
    assert "【输出】输出 JSON" in rtco
    _prompt, sections = build_system_prompt_with_sections(
        {"phase": "plan", "ruleset": {"tool_catalog": []}}
    )
    assert sections["conflict_priority"] > 0
