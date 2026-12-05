import copy

from app.application.diagnosis_service import diagnose_snapshots
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.reachability_service import ending_reachability
from app.application.replan_service import choose_recovery_link, replan_eligible
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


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


def test_resolve_node_applies_replan_after_guide_exhausted() -> None:
    room_id, profile = _custom_room()
    service = GameService(llm=ResolveLLM())
    service.start(room_id)

    # 把当前节点改成“唯一出口被不可满足条件挡住”，并预置提示已耗尽。
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_01"
        state["guide_attempts"] = {"kn_01": 3}
        state["turns_since_progress"] = 3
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
    assert action["replan_reason"] == "guide_attempts_exhausted"
    assert action["routing_decision"]["replan"] is True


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
                "routing_decision": {"source": "llm"},
                "replan_triggered": True,
                "replan_reason": "guide_attempts_exhausted",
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
