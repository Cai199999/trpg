import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "eval_progress.py"
spec = importlib.util.spec_from_file_location("eval_progress", SCRIPT)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


def _payload(status: str, *, ending: bool = False) -> dict:
    routing = {"source": "llm"}
    if ending:
        routing["ending_id"] = "ending_silence"
    return {
        "payload": {
            "turn_id": status,
            "entry_kind": "action",
            "intent_label": "investigate",
            "routing_decision": routing,
            "rag_recalled_items": [],
            "tool_calls": [],
            "guide_attempt_count": 0,
            "extra": {"progress": {"status": status}},
            "ending_reachability_check": {
                "current_node": "kn_05",
                "unreachable_nodes": [],
                "cycles": [],
                "ending_count": 1,
                "semantic_reachable_ending_ids": ["ending_silence"],
                "semantic_blocked_ending_ids": [],
            },
        }
    }


def test_summarize_and_aggregate_progress() -> None:
    room = {
        "room_id": 1,
        "title": "第十三声钟",
        "ruleset_id": "coc7e",
        "status": "ended",
        "mode": "ai_gm",
        "state": {"ending_id": "ending_silence", "ending": "钟声停了"},
        "payloads": [
            _payload("node"),
            _payload("cost"),
            _payload("flavor"),
            _payload("ending", ending=True),
        ],
    }
    row = module.summarize_room(room)
    assert row["completed"] is True
    assert row["progress"] == {"ending": 1, "node": 1, "cost": 1, "flavor": 1}
    assert row["node_advance_rate"] == 0.5
    assert row["gain_rate"] == 0.25
    assert row["stalled_rate"] == 0.25

    summary = module.aggregate([row, dict(row, room_id=2)])
    assert summary["rooms"] == 2
    assert summary["completed"] == 2
    assert summary["actions"] == 8
    assert summary["node_advance_rate"] == 0.5
    assert summary["gain_rate"] == 0.25
    assert summary["stalled_rate"] == 0.25
