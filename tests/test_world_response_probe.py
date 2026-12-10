import json
from pathlib import Path


def test_world_response_probe_report_is_consistent() -> None:
    path = Path("data/golden/world_response/2026-12-10_castle_real.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["schema_version"] == "world_response_probe.v1"
    assert report["module_id"] == "the_sleepless_castle"
    rows = report["rows"]
    assert len(rows) == 10
    assert len(rows) == report["summary"]["actions"] == 10
    assert report["summary"]["responded"] == sum(1 for row in rows if row["responded"])
    assert report["summary"]["meaningful"] == sum(
        1 for row in rows if row["meaningful"]
    )
    for row in rows:
        assert row["action"]
        assert row["narration"]


def test_world_response_probe_has_manual_review_note() -> None:
    readme = Path("data/golden/world_response/README.md").read_text(encoding="utf-8")
    assert "不能只看 responded 比例" in readme
    assert "必须读 GM 叙事" in readme
