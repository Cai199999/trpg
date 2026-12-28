"""运行期 LLM 提议 dynamic 节点 / 兜底结局：受控扩展与审计。"""

from __future__ import annotations

import copy

from support import inline_character
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.replan_service import materialize_dynamic_node
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.story_blueprint import check_projection_drift
from app.domain.session_overlay import effective_run_sheet
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的灯塔亮着微光。你下一步做什么？")
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，故事在灯塔下收束。")
        return LLMResult(narration="风从走廊尽头吹来。你下一步做什么？")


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
            tags=["ocean", "investigation", "dark"],
            character=inline_character(),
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


def test_runtime_dynamic_node_is_generated_audited_and_returns_to_mainline() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        node = sheet["key_nodes"][0]
        node_id = node["id"]
        original_target = node["links"][0]["to"]
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["node_beats"] = {
            node_id: max(1, int(node.get("beats_required") or 1))
        }
        service.repo.update_state(session, room, state)

    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": "success",
                "dynamic_node": {
                    "title": "屋顶的湿脚印",
                    "summary": "玩家离开主线，转入灯塔屋顶查看新出现的水渍脚印。",
                    "guidance": "在屋顶确认脚印通向后塔的窗台，再回到原调查线。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    dynamic_id = result["result"]["next"]
    assert dynamic_id.startswith("dynamic__")
    state = dict(room.state_json or {})
    assert state["current_node_id"] == dynamic_id
    assert dynamic_id in state["dynamic_nodes_created"]

    with db_session() as session:
        saved = session.get(Room, room_id)
        sheet = dict(saved.run_sheet_json or {})
        saved_state = dict(saved.state_json or {})
        overlay = saved_state.get("session_overlay") or {}
        assert not any(
            item.get("id") == dynamic_id for item in sheet.get("key_nodes") or []
        )
        overlay_dynamic = [
            item
            for item in (overlay.get("dynamic_nodes") or [])
            if isinstance(item, dict)
        ]
        assert any(item.get("id") == dynamic_id for item in overlay_dynamic)
        effective = effective_run_sheet(sheet, saved_state)
        dynamic_node = next(
            item for item in effective["key_nodes"] if item["id"] == dynamic_id
        )
        assert dynamic_node["kind"] == "dynamic"
        assert dynamic_node["title"] == "屋顶的湿脚印"
        assert dynamic_node["summary"]
        assert dynamic_node["links"][0]["to"] == original_target
        assert not dynamic_node.get("key_items")
        assert check_projection_drift(sheet.get("blueprint"), sheet) == []

    generated_events = [
        event
        for event in service.get_events(room_id)
        if event["type"] == "story.node.generated"
    ]
    assert generated_events
    payload = generated_events[-1]["payload"]
    assert payload["node_id"] == dynamic_id
    assert payload["source_node_id"] == node_id
    assert payload["target_node_id"] == original_target
    assert payload["title"] == "屋顶的湿脚印"

    # 动态节点只有 1 拍，解决后沿返回边回到原主线目标。
    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        result2 = service.tools.execute(
            ctx2,
            "resolve_node",
            {"node_id": dynamic_id, "outcome": "success"},
        )
    finally:
        db2.__exit__(None, None, None)
    assert result2["ok"] is True, result2
    assert result2["result"]["next"] == original_target
    assert dict(room2.state_json or {})["current_node_id"] == original_target


def test_dynamic_node_materialization_respects_limit_and_invalid_payload() -> None:
    sheet = {
        "key_nodes": [
            {
                "id": "a",
                "title": "A",
                "scene_id": "s",
                "links": [{"to": "b", "kind": "clue"}],
                "recommended_capabilities": [],
            },
            {"id": "b", "title": "B", "scene_id": "s", "links": []},
        ]
    }
    assert (
        materialize_dynamic_node(
            sheet,
            sheet["key_nodes"][0],
            sheet["key_nodes"][0]["links"][0],
            {"title": "", "summary": "x"},
            max_nodes=2,
        )
        is None
    )
    made = materialize_dynamic_node(
        sheet,
        sheet["key_nodes"][0],
        sheet["key_nodes"][0]["links"][0],
        {"title": "新场景", "summary": "临时调查点"},
        max_nodes=1,
    )
    assert made is not None
    made2 = materialize_dynamic_node(
        sheet,
        sheet["key_nodes"][0],
        sheet["key_nodes"][0]["links"][0],
        {"title": "第二个", "summary": "超过上限"},
        max_nodes=1,
    )
    assert made2 is None


def test_runtime_dynamic_ending_uses_llm_proposal_only_when_no_preset_ending() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        sheet["endings"] = []
        final_node = next(
            node for node in sheet["key_nodes"] if not node.get("links")
        )
        final_node["beats_required"] = 1
        state = dict(room.state_json or {})
        state["current_node_id"] = final_node["id"]
        state["node_beats"] = {final_node["id"]: 1}
        state["resolved_nodes"] = [
            node["id"] for node in sheet["key_nodes"] if node["id"] != final_node["id"]
        ]
        room.run_sheet_json = sheet
        service.repo.update_state(session, room, state)
        final_id = final_node["id"]

    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": final_id,
                "outcome": "success",
                "dynamic_ending": {
                    "title": "潮声里的答案",
                    "summary": "调查者带着最后一份记录离开灯塔，真相被保存下来。",
                    "epilogue": "潮水退去，灯塔的灯在清晨重新亮起。",
                    "theme_axis": "truth",
                    "value_tradeoff": "用公开真相换取安全离场。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    with db_session() as session:
        saved = session.get(Room, room_id)
        state = dict(saved.state_json or {})
        assert saved.status == "ended"
        overlay = state.get("session_overlay") or {}
        assert any(
            item.get("id") == "ending_generated"
            for item in (overlay.get("generated_endings") or [])
            if isinstance(item, dict)
        )
        assert not any(
            item.get("id") == "ending_generated"
            for item in (saved.run_sheet_json or {}).get("endings") or []
        )
    assert state["ending_id"] == "ending_generated"
    assert state["ending_kind"] == "generated"
    assert state["ending_source"] == "llm_proposed"
    assert state["ending_title"] == "潮声里的答案"
    assert "真相被保存" in state["ending"]
    assert state["ending_epilogue"] == "潮水退去，灯塔的灯在清晨重新亮起。"
    ending_event = next(
        event for event in service.get_events(room_id) if event["type"] == "ending.reached"
    )
    assert ending_event["payload"]["source"] == "llm_proposed"
    assert ending_event["payload"]["ending_id"] == "ending_generated"


def test_dynamic_node_proposal_is_deferred_across_multi_beat_node() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        node = sheet["key_nodes"][0]
        node_id = node["id"]
        assert max(1, int(node.get("beats_required") or 1)) >= 2
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["node_beats"] = {node_id: 0}
        service.repo.update_state(session, room, state)
        target = node["links"][0]["to"]

    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        first = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": "success",
                "dynamic_node": {
                    "title": "雨棚后的窄巷",
                    "summary": "玩家先在中间拍提出转入窄巷查看脚印，等当前节点完成后再进入。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert first["ok"] is True, first
    assert first["result"].get("partial") is True
    assert not [e for e in service.get_events(room_id) if e["type"] == "story.node.generated"]
    with db_session() as session:
        saved = session.get(Room, room_id)
        state = dict(saved.state_json or {})
        assert state.get("pending_dynamic_node", {}).get("source_node_id") == node_id

    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        second = service.tools.execute(
            ctx2,
            "resolve_node",
            {"node_id": node_id, "outcome": "success"},
        )
    finally:
        db2.__exit__(None, None, None)
    assert second["ok"] is True, second
    assert str(second["result"].get("next") or "").startswith("dynamic__")
    generated = [e for e in service.get_events(room_id) if e["type"] == "story.node.generated"]
    assert generated
    assert generated[-1]["payload"]["node_id"] == second["result"]["next"]
    assert generated[-1]["payload"]["target_node_id"] == target
    with db_session() as session:
        saved = session.get(Room, room_id)
        assert "pending_dynamic_node" not in (saved.state_json or {})


def test_dynamic_branch_agent_chain_suspends_and_resumes_mainline(monkeypatch) -> None:
    from app.application.dynamic_branch_service import DynamicBranchService
    from app.domain.dynamic_branch import active_branch, branch_context_payload

    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        node = sheet["key_nodes"][0]
        node_id = node["id"]
        original_target = node["links"][0]["to"]
        state = dict(room.state_json or {})
        state["current_node_id"] = node_id
        state["node_beats"] = {
            node_id: max(1, int(node.get("beats_required") or 1))
        }
        service.repo.update_state(session, room, state)

    def fake_plan(self, **kwargs):
        return {
            "nodes": [
                {
                    "title": "灯塔屋顶",
                    "summary": "屋顶上有刚留下的水渍脚印。",
                    "guidance": "确认脚印通向后塔窗台后回到原调查线。",
                },
                {
                    "title": "后塔窗台",
                    "summary": "窗台上的铁锁有新鲜撬痕。",
                    "guidance": "记下撬痕后回到原调查线。",
                },
            ],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        }

    monkeypatch.setattr(DynamicBranchService, "plan_branch", fake_plan)
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "resolve_node",
            {
                "node_id": node_id,
                "outcome": "success",
                "dynamic_node": {
                    "title": "屋顶的湿脚印",
                    "summary": "玩家离开主线去灯塔屋顶查看脚印。",
                    "guidance": "查完回到原调查线。",
                },
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    first_id = result["result"]["next"]
    assert first_id.startswith("dynamic__")
    state = dict(room.state_json or {})
    active = active_branch(state)
    assert active is not None, state.get("dynamic_branch")
    assert len(active["node_ids"]) == 2
    assert active["return_to"] == original_target
    assert state["current_node_id"] == first_id
    second_id = active["node_ids"][1]

    with db_session() as session:
        saved = session.get(Room, room_id)
        overlay = (saved.state_json or {}).get("session_overlay") or {}
        branch_nodes = [
            item
            for item in (overlay.get("dynamic_nodes") or [])
            if isinstance(item, dict) and (item.get("dynamic") or {}).get("branch_id")
        ]
        assert len(branch_nodes) == 2

    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        result2 = service.tools.execute(
            ctx2,
            "resolve_node",
            {"node_id": first_id, "outcome": "success"},
        )
    finally:
        db2.__exit__(None, None, None)
    assert result2["ok"] is True, result2
    assert result2["result"]["next"] == second_id
    assert active_branch(dict(room2.state_json or {})) is not None

    ctx3, room3, db3 = _ctx(service, room_id, profile["id"])
    try:
        result3 = service.tools.execute(
            ctx3,
            "resolve_node",
            {"node_id": second_id, "outcome": "success"},
        )
    finally:
        db3.__exit__(None, None, None)
    assert result3["ok"] is True, result3
    assert result3["result"]["next"] == original_target
    final_state = dict(room3.state_json or {})
    assert final_state["current_node_id"] == original_target
    assert active_branch(final_state) is None
    branch_ctx = branch_context_payload(final_state)
    assert branch_ctx["active"] is None
    assert branch_ctx["recent"]
    assert "灯塔屋顶" in branch_ctx["recent"][-1]["summary"]

    event_types = [event["type"] for event in service.get_events(room_id)]
    assert "story.branch.entered" in event_types
    assert "story.branch.exited" in event_types


def test_offpath_action_deterministically_enters_branch_without_resolving_anchor(
    monkeypatch,
) -> None:
    from app.application.dynamic_branch_service import (
        DynamicBranchService,
        is_offpath_action,
    )
    from app.config import settings
    from app.domain.dynamic_branch import active_branch

    assert is_offpath_action("我离开这里去外面看看", {"title": "钟楼门厅"}, "move")
    assert not is_offpath_action("我检查钟楼门厅的壁炉", {"title": "钟楼门厅"}, "investigate")

    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "灯塔外的仓库",
                    "summary": "仓库门缝里透出微弱灯光。",
                    "guidance": "查看后回到原主线。",
                }
            ],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        anchor_id = str(state.get("current_node_id") or "")
        assert anchor_id

    service.act(room_id, "我离开这里，去外面仓库看看", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    active = active_branch(state)
    assert active is not None, state.get("dynamic_branch")
    assert active["anchor_node_id"] == anchor_id
    assert anchor_id not in (state.get("resolved_nodes") or [])
    assert str(state.get("current_node_id") or "").startswith("dynamic__")
    assert active["node_titles"] == ["灯塔外的仓库"]
