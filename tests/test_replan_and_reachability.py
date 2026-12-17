import copy

from sqlalchemy import select

from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.reachability_service import ending_reachability
from app.application.replan_service import (
    apply_recovery_cost,
    choose_recovery_link,
    consume_recovery_availability,
    materialize_recovery_node,
    replan_eligible,
)
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.infrastructure.db.models import Event, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from app.domain.session_overlay import effective_run_sheet


class ResolveLLM:
    """固定尝试结算当前节点；用于验证条件阻塞时的恢复边。"""

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "resolve_node",
                        "args": {"node_id": "kn_01", "outcome": "success"},
                    }
                ],
            )
        if context.get("phase") == "start":
            return LLMResult(narration="雨停在灯塔外。")
        return LLMResult(narration="你处理了铁门，继续向里走。")


def _custom_profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _custom_room() -> tuple[int, dict]:
    profile = _custom_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def _sheet() -> dict:
    return {
        "key_nodes": [
            {
                "id": "a",
                "links": [
                    {"to": "b", "condition": "resolved:a"},
                    {"to": "missing", "condition": "flag:never"},
                ],
                "flags_by_outcome": {"success": ["opened"]},
            },
            {"id": "b", "links": [{"to": "c"}], "flags_by_outcome": {}},
            {"id": "c", "links": [], "flags_by_outcome": {}},
        ],
        "clues": [
            {"id": "clue_a", "node_id": "a"},
            {"id": "clue_b", "node_id": "b"},
        ],
        "endings": [
            {"id": "reachable_clues", "condition": "clues>=2"},
            {"id": "reachable_flag", "condition": "flag:opened"},
            {"id": "blocked_clue", "condition": "clue:missing"},
            {"id": "keyword_only", "keywords": ["离开"]},
        ],
    }


def test_semantic_reachability_checks_resources_not_just_edges() -> None:
    result = ending_reachability(_sheet(), {}, "a")
    assert set(result["reachable_ending_ids"]) == {
        "reachable_clues",
        "reachable_flag",
        "keyword_only",
    }
    assert result["blocked_ending_ids"] == ["blocked_clue"]
    assert result["resources"]["clue_count"] == 2
    blocked = next(item for item in result["endings"] if item["id"] == "blocked_clue")
    assert blocked["reasons"]


def test_semantic_reachability_skips_condition_blocked_paths() -> None:
    sheet = {
        "key_nodes": [
            {"id": "a", "links": [{"to": "b", "condition": "flag:never"}]},
            {"id": "b", "links": []},
        ],
        "clues": [{"id": "clue_b", "node_id": "b"}],
        "endings": [{"id": "blocked_by_path", "condition": "clue:clue_b"}],
    }
    result = ending_reachability(sheet, {}, "a")
    assert result["blocked_ending_ids"] == ["blocked_by_path"]
    assert "b" not in result["resources"]["reachable_nodes"]
    assert result["resources"]["clue_count"] == 0


def test_semantic_reachability_unknown_condition_is_not_reachable() -> None:
    sheet = {
        "key_nodes": [{"id": "a", "links": []}],
        "endings": [{"id": "unknown", "condition": "mystery:condition"}],
    }
    result = ending_reachability(sheet, {}, "a")
    assert result["blocked_ending_ids"] == ["unknown"]
    assert result["unknown_ending_ids"] == ["unknown"]


def test_replan_eligibility_and_recovery_link() -> None:
    state = {
        "guide_attempts": {"a": 3},
        "turns_since_progress": 4,
        "resolved_nodes": [],
    }
    eligible, reason = replan_eligible(state, "a", 3)
    assert eligible is True
    assert reason == "guide_attempts_exhausted"

    node = {
        "id": "a",
        "links": [
            {"to": "b", "condition": "flag:never"},
            {"to": "c", "condition": "resolved:a"},
        ],
    }
    recovery = choose_recovery_link(
        _sheet(), node, {"resolved_nodes": ["a"]}, "success", "我推门"
    )
    assert recovery is not None
    # 优先选择条件已满足、只是关键词没命中的那条。
    assert recovery["to"] == "c"
    assert recovery["condition_met"] is True


def _block_kn01(room_id: int) -> None:
    """把 kn_01 改成“唯一出口被不可满足条件挡住”，并预置提示已耗尽。"""
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_01"
        state["guide_attempts"] = {"kn_01": 10}
        state["turns_since_progress"] = 10
        repo.update_state(session, room, state)
        # 必须深拷贝：就地改嵌套节点会让 SQLAlchemy 认为新旧值相同。
        sheet = copy.deepcopy(room.run_sheet_json or {})
        for node in sheet.get("key_nodes", []):
            if node.get("id") == "kn_01":
                node["links"] = [
                    {
                        "to": "kn_02",
                        "kind": "clue",
                        "condition": "flag:never_happens",
                    }
                ]
        room.run_sheet_json = sheet


def test_materialize_recovery_node_adds_deterministic_node_and_edge() -> None:
    sheet = _sheet()
    source = sheet["key_nodes"][0]
    recovery = {"to": "b", "kind": "clue", "condition_met": False}
    node = materialize_recovery_node(
        sheet,
        source,
        recovery,
        reason="guide_attempts_exhausted",
        clock_min=5,
        max_nodes=2,
        turn_id="t1",
    )
    assert node is not None
    assert node["id"] == "recovery__a__1"
    assert node["recovery"]["source_node_id"] == "a"
    assert node["recovery"]["target_node_id"] == "b"
    assert node["recovery"]["cost"] == {
        "clock_min": 5,
        "scars": 1,
        "flags": ["recovery_used"],
    }
    assert sheet["key_nodes"][-1]["id"] == node["id"]
    edge = [link for link in source["links"] if link["to"] == node["id"]]
    assert edge
    assert edge[0]["condition"] == f"flag:{node['recovery']['availability_flag']}"

    # 同一 source 的 id 序号确定，便于重放。
    second = materialize_recovery_node(
        sheet, source, recovery, reason="x", clock_min=5, max_nodes=2
    )
    assert second is not None
    assert second["id"] == "recovery__a__2"
    # 达到节点上限后拒绝物化，调用方应回退旧策略。
    assert (
        materialize_recovery_node(
            sheet, source, recovery, reason="x", clock_min=5, max_nodes=2
        )
        is None
    )


def test_recovery_cost_opens_edge_and_is_consumed_on_resolution() -> None:
    sheet = _sheet()
    source = sheet["key_nodes"][0]
    node = materialize_recovery_node(
        sheet, source, {"to": "b"}, reason="r", clock_min=5, max_nodes=4
    )
    assert node is not None
    state = {"clock_min": 3, "flags": ["opened"]}
    result = apply_recovery_cost(state, node)
    assert state["clock_min"] == 8
    assert result["clock_min_delta"] == 5
    assert state["recovery_scars"] == 1
    availability = node["recovery"]["availability_flag"]
    assert set(state["flags"]) == {"opened", "recovery_used", availability}
    assert consume_recovery_availability(state, node) == availability
    assert availability not in state["flags"]


def test_resolve_node_materializes_recovery_node_and_auto_advances() -> None:
    room_id, profile = _custom_room()
    service = GameService(llm=ResolveLLM())
    service.start(room_id)
    _block_kn01(room_id)

    service.act(room_id, "我处理地下室铁门", profile_id=profile["id"])

    view = service.get_session(room_id, profile["id"])
    recovery_id = view.state["current_node_id"]
    assert recovery_id.startswith("recovery__kn_01__")

    with db_session() as session:
        room = session.get(Room, room_id)
        state = room.state_json
        state = dict(state or {})
        overlay = state.get("session_overlay") or {}
        assert any(
            item.get("id") == recovery_id
            for item in (overlay.get("recovery_nodes") or [])
            if isinstance(item, dict)
        )
        assert not any(
            node.get("kind") == "recovery"
            for node in (room.run_sheet_json or {}).get("key_nodes") or []
        )
        effective = effective_run_sheet(room.run_sheet_json or {}, state)
        nodes = {node["id"]: node for node in effective["key_nodes"]}
        assert recovery_id in nodes
        recovery = nodes[recovery_id]
        assert recovery["kind"] == "recovery"
        assert recovery["links"][0]["to"] == "kn_02"
        source = nodes["kn_01"]
        recovery_links = [link for link in source["links"] if link["to"] == recovery_id]
        assert len(recovery_links) == 1
        availability = recovery["recovery"]["availability_flag"]
        assert recovery_links[0]["condition"] == f"flag:{availability}"
        assert state["recovery_scars"] == 1
        assert "recovery_used" in state["flags"]
        assert availability in state["flags"]
        events = session.scalars(
            select(Event).where(
                Event.room_id == room_id,
                Event.type == "recovery.node.created",
            )
        ).all()
        assert len(events) == 1

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    assert action["replan_triggered"] is True
    assert action["replan_reason"] == "guide_attempts_exhausted"
    assert action["replan_mode"] == "recovery_node"
    assert action["recovery_node_id"] == recovery_id
    assert action["recovery_cost"]["clock_min_delta"] == 5
    assert action["routing_decision"]["replan_mode"] == "recovery_node"

    # 下一回合任意行动都会自动通过 recovery 节点，抵达原目的地。
    service.act(room_id, "沿着侧路继续前进", profile_id=profile["id"])
    view = service.get_session(room_id, profile["id"])
    assert view.state["current_node_id"] == "kn_02"
    assert recovery_id in view.state["resolved_nodes"]
    assert availability not in view.state["flags"]


def test_replan_falls_back_to_relaxed_edge_at_node_cap(monkeypatch) -> None:
    monkeypatch.setattr(settings, "recovery_max_nodes", 0)
    room_id, profile = _custom_room()
    service = GameService(llm=ResolveLLM())
    service.start(room_id)
    _block_kn01(room_id)

    service.act(room_id, "我处理地下室铁门", profile_id=profile["id"])

    view = service.get_session(room_id, profile["id"])
    assert view.state["current_node_id"] == "kn_02"

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    action = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )
    assert action["replan_triggered"] is True
    assert action["replan_mode"] == "relaxed_edge"

    with db_session() as session:
        room = session.get(Room, room_id)
        assert not any(
            node.get("kind") == "recovery" for node in room.run_sheet_json["key_nodes"]
        )
        overlay = (room.state_json or {}).get("session_overlay") or {}
        assert not overlay.get("recovery_nodes")


def test_diagnosis_reports_blocked_endings_and_replans() -> None:
    graph = {
        "current_node": "a",
        "unreachable_nodes": [],
        "cycles": [],
        "ending_count": 2,
        "semantic_reachable_ending_ids": [],
        "semantic_blocked_ending_ids": ["e1", "e2"],
        "semantic_unknown_ending_ids": [],
    }
    snapshots = [
        {
            "payload": {
                "turn_id": "t1",
                "entry_kind": "action",
                "intent_label": "move",
                "routing_decision": {
                    "source": "llm",
                    "replan_mode": "recovery_node",
                },
                "replan_triggered": True,
                "replan_reason": "guide_attempts_exhausted",
                "replan_mode": "recovery_node",
                "ending_reachability_check": graph,
            }
        }
    ]
    report = diagnose_snapshots(snapshots, room_id=1, ruleset_mode="custom")
    codes = {finding["code"] for finding in report["findings"]}
    assert "graph.no_reachable_ending" in codes
    assert report["status"] == "critical"
    assert report["metrics"]["replan_count"] == 1
    assert report["metrics"]["replan_reasons"] == {"guide_attempts_exhausted": 1}
    assert report["metrics"]["replan_modes"] == {"recovery_node": 1}
    assert report["metrics"]["recovery_nodes_created"] == 1
    assert report["metrics"]["relaxed_edge_replans"] == 0
