import json
from pathlib import Path

GOLDEN_DIR = Path("data/golden/stories")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_story_golden_manifest_and_schema() -> None:
    manifest = _load(GOLDEN_DIR / "manifest.json")
    assert manifest["schema_version"] == "story_golden_index.v1"
    assert manifest["items"]

    for item in manifest["items"]:
        golden = _load(GOLDEN_DIR / item["path"])
        assert golden["schema_version"] == "story_golden.v1"
        assert golden["source"]["room_id"] > 0
        assert golden["source"]["module_id"] == item["module_id"]
        assert golden["observed"]["actions"] == item["actions"]
        assert golden["observed"]["ending"]["ending_id"] == item["ending_id"]
        assert golden["turns"]
        assert golden["events"]
        if golden.get("review"):
            assert golden["review"]["method"]


def test_story_golden_turns_cover_all_actions() -> None:
    manifest = _load(GOLDEN_DIR / "manifest.json")
    for item in manifest["items"]:
        golden = _load(GOLDEN_DIR / item["path"])
        events = golden["events"]
        assert [event["seq"] for event in events] == sorted(
            event["seq"] for event in events
        )
        actions = [event for event in events if event["type"] == "action.declared"]
        assert len(golden["turns"]) == len(actions)
        assert golden["observed"]["actions"] == len(actions)
        assert len(events) == sum(golden["observed"]["event_counts"].values())
        for turn in golden["turns"]:
            assert turn["action"]
            assert turn["event_seq_range"][0] <= turn["event_seq_range"][1]


def test_story_golden_expectations_are_regression_targets() -> None:
    manifest = _load(GOLDEN_DIR / "manifest.json")
    for item in manifest["items"]:
        golden = _load(GOLDEN_DIR / item["path"])
        expectations = golden["expectations"]
        assert expectations["completed"] is True
        assert expectations["public_checks_per_turn_max"] == 1
        assert expectations["ai_messages_per_narrative_max"] == 1
        assert expectations["visible_tool_errors"] == 0
        # 历史偏差必须被记录，而不是假装黄金集已经达标。
        assert golden["observed"]["visible_tool_errors"] == 0
        assert golden["observed"]["quality_flags"]
