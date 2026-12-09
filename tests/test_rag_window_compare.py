import json
from pathlib import Path

from scripts.rag_window_compare import main as compare_main


def test_rag_window_compare_reports_decision(tmp_path, monkeypatch, capsys) -> None:
    twelve = tmp_path / "recent12.json"
    eight = tmp_path / "recent8.json"
    twelve.write_text(
        json.dumps(
            {
                "summary": {
                    "completion_rate": 1.0,
                    "required_fact_recall_avg": 0.95,
                    "total_tokens": 1000,
                },
                "leaks": 1,
            }
        ),
        encoding="utf-8",
    )
    eight.write_text(
        json.dumps(
            {
                "summary": {
                    "completion_rate": 1.0,
                    "required_fact_recall_avg": 0.95,
                    "total_tokens": 900,
                },
                "leaks": 1,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "sys.argv", ["rag_window_compare.py", str(twelve), str(eight)]
    )
    assert compare_main() == 0
    output = capsys.readouterr().out
    assert "可考虑 recent=8" in output
