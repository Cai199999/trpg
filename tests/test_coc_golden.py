import importlib.util
from pathlib import Path

from app.application.style_metrics import metrics_from_events

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_coc_golden.py"
spec = importlib.util.spec_from_file_location("build_coc_golden", SCRIPT)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)

COMPARE_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "compare_coc_style.py"
)
compare_spec = importlib.util.spec_from_file_location(
    "compare_coc_style", COMPARE_SCRIPT
)
compare_module = importlib.util.module_from_spec(compare_spec)
assert compare_spec.loader is not None
compare_spec.loader.exec_module(compare_module)


SAMPLE_SRT = """1
00:00:01,000 --> 00:00:04,000
你推开门，里面很暗。

2
00:00:04,500 --> 00:00:08,000
我用手电照向角落，并进行侦查检定。

3
00:00:12,000 --> 00:00:15,000
他突然停下，远处传来脚步声。

4
00:00:15,200 --> 00:00:18,000
你们要进去吗？
"""


def test_parse_group_and_stats(tmp_path: Path) -> None:
    srt_path = tmp_path / "BVtest.srt"
    srt_path.write_text(SAMPLE_SRT, encoding="utf-8")

    cues = module.parse_srt(srt_path)
    assert len(cues) == 4
    assert cues[0]["start"] == 1.0
    assert cues[-1]["end"] == 18.0

    segments = module.group_segments(cues)
    assert len(segments) == 2
    assert segments[0]["kind"] == "check"
    assert segments[1]["kind"] == "question"

    stats = module.build_stats(segments, 18.0)
    assert stats["segments"] == 2
    assert stats["checks"] == 1
    assert stats["kind_counts"]["check"] == 1
    assert stats["avg_segment_chars"] > 0


def test_reference_stats_map_to_ai_metric_names() -> None:
    stats = {
        "kind_ratio": {"player": 0.142, "gm": 0.075},
        "avg_segment_chars": 71.9,
        "checks_per_10min": 3.08,
    }
    assert compare_module.reference_value("player_ratio", stats) == 0.142
    assert compare_module.reference_value("gm_ratio", stats) == 0.075
    assert compare_module.reference_value("avg_narration_chars", stats) == 71.9
    assert compare_module.reference_value("checks_per_10min", stats) == 3.08


def test_style_metrics_from_events() -> None:
    events = [
        {"type": "action.declared", "payload": {"text": "我推门"}},
        {"type": "check.resolved", "payload": {"state": "failure"}},
        {
            "type": "narrative.completed",
            "payload": {"text": "门后很暗，远处传来脚步声。"},
        },
    ]
    metrics = metrics_from_events(events, 10)
    assert metrics["checks"] == 1
    assert metrics["checks_per_10min"] == 1.0
    assert metrics["player_ratio"] == 0.5
    assert metrics["hook_count"] == 1
