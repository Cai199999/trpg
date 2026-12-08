from app.application.debug_snapshot import _rag_used_items, graph_snapshot
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.llm.base import LLMResult


class AskPlayerLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "ask_player",
                        "args": {
                            "question": "你要先查左边还是右边？",
                            "options": ["先查左边", "先查右边"],
                        },
                    }
                ],
            )
        return LLMResult(narration="你停下来，等待自己做出决定。")


def _profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _room() -> tuple[int, dict]:
    profile = _profile()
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


def test_action_turn_snapshot_archives_routing_rag_and_raw_output() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    service.act(room_id, "我撬开地下室的铁门", profile_id=profile["id"])

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    assert snapshots
    assert any(
        item["payload"].get("intent_label") == "session_start" for item in snapshots
    )
    action = next(
        item for item in snapshots if item["payload"].get("entry_kind") == "action"
    )
    payload = action["payload"]
    assert payload["player_input"] == "我撬开地下室的铁门"
    assert payload["intent_label"] == "item"
    assert payload["intent_confidence"] > 0
    assert payload["intent_signals"]
    assert payload["current_key_node"]
    assert payload["candidate_next_nodes"]
    assert payload["precondition_status"]
    assert payload["routing_decision"]["source"] in {"llm", "auto"}
    assert isinstance(payload["rag_recalled_items"], list)
    assert payload["raw_llm_output"]["narrate_narration"]
    assert payload["tool_calls"]
    assert payload["final_narrative"]
    assert payload["ending_reachability_check"]["ending_count"] >= 1
    assert action["ruleset_mode"] == "custom"
    # P0：每回合快照记录 plan/narrate 的 prompt 分段预算。
    assert payload["extra"]["prompt_sections"]["plan"]["estimated_total"] > 0
    assert payload["extra"]["prompt_sections"]["narrate"]["estimated_total"] > 0
    assert "messages" in payload["extra"]["prompt_sections"]["plan"]["context"]

    start = next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "session_start"
    )
    assert start["extra"]["prompt_sections"]["start"]["estimated_total"] > 0


def test_question_answer_snapshot_is_archived() -> None:
    room_id, profile = _room()
    service = GameService(llm=AskPlayerLLM())
    service.start(room_id)
    view = service.act(room_id, "我看看四周", profile_id=profile["id"])
    assert view.question is not None
    service.answer_question(room_id, profile["id"], view.question["id"], "先查左边")

    snapshots = service.list_turn_snapshots(room_id, profile["id"])
    answer = next(
        item
        for item in snapshots
        if item["payload"].get("entry_kind") == "question_answer"
    )
    assert answer["payload"]["player_input"] == "先查左边"
    assert answer["payload"]["intent_label"] == "investigate"
    assert answer["payload"]["secondary_node_logged"] is True
    assert answer["payload"]["extra"]["question_id"] == view.question["id"]


def test_feedback_list_is_archived_and_host_readable() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    service.submit_feedback(
        room_id, profile["id"], "room", str(room_id), "overall", 5, "不错。"
    )
    items = service.list_feedback(room_id, profile["id"])
    assert len(items) == 1
    assert items[0]["dimension"] == "overall"
    assert items[0]["score"] == 5
    assert items[0]["comment"] == "不错。"


def test_graph_snapshot_detects_cycle_and_unreachable_node() -> None:
    run_sheet = {
        "key_nodes": [
            {"id": "a", "links": [{"to": "b"}]},
            {"id": "b", "links": [{"to": "a"}]},
            {"id": "c", "links": []},
        ],
        "endings": [{"id": "e1", "summary": "结束"}],
    }
    check = graph_snapshot(run_sheet, "a")
    assert check["reachable_nodes"] == ["a", "b"]
    assert check["unreachable_nodes"] == ["c"]
    assert check["cycles"]
    assert check["ending_count"] == 1


def test_rag_used_items_requires_distinctive_overlap() -> None:
    items = [
        {"seq": 1, "text": "钟楼门上有抓痕", "source": "keyword"},
        {"seq": 2, "text": "远处传来雨声", "source": "bm25"},
        # 只有“的门”这种公共 bigram，没有短语级复用，不算使用。
        {"seq": 3, "text": "钟楼的门开着", "source": "bm25"},
    ]

    used = _rag_used_items(items, "你注意到钟楼门上的抓痕。", "我看看门")

    assert [item["seq"] for item in used] == [1]
