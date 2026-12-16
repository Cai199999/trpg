"""故事量化代理指标：确定性、边界与黄金集快照回归。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_metrics_module():
    path = ROOT / "scripts" / "story_quant_metrics.py"
    spec = importlib.util.spec_from_file_location("story_quant_metrics", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["story_quant_metrics"] = module
    spec.loader.exec_module(module)
    return module


def test_text_metrics_is_deterministic_and_handles_dialogue() -> None:
    metrics = _load_metrics_module()
    text = "雨点落在门厅的地毯上。\n\n「别上楼，」维尔太太低声说。"
    first = metrics.text_metrics(text, dialogue_units=text.split("\n\n"))
    second = metrics.text_metrics(text, dialogue_units=text.split("\n\n"))
    assert first == second
    assert first["sentence_count"] >= 2
    assert first["dialogue_ratio"] > 0
    assert first["common_chars"]["gb2312_level1_coverage"] > 0.8
    assert 0 <= first["mattr_char_w100"] <= 1


def test_module_public_corpus_excludes_private_material() -> None:
    metrics = _load_metrics_module()
    module = json.loads(
        (ROOT / "app/content/packs/core_coc7e/modules/the_sleepless_castle.json")
        .read_text(encoding="utf-8")
    )
    corpus, meta = metrics.module_public_corpus(module)
    assert "gm_truth" in meta["excluded_private_fields"]
    assert module["gm_truth"] not in corpus
    assert module["npcs"][0]["secret"] not in corpus
    # 黑色秘密原文不能进入公开故事语料。
    assert "她每晚用自己保管的钥匙打开塔楼的门" not in corpus
    assert meta["unique_entry_count"] > 50
    assert "钥匙" in corpus


def test_module_structure_hard_facts_hold() -> None:
    metrics = _load_metrics_module()
    module = json.loads(
        (ROOT / "app/content/packs/core_coc7e/modules/the_sleepless_castle.json")
        .read_text(encoding="utf-8")
    )
    structure = metrics.module_structure_metrics(module)
    assert structure["graph_status"] == "pass"
    assert structure["node_count"] == 5
    assert structure["reachable_nodes"] == 5
    assert structure["cycles"] == 0
    assert structure["unknown_links"] == 0
    assert structure["clue_count"] == 12
    assert structure["ending_count"] == 9
    assert structure["ending_choice_count"] == 4
    assert structure["clue_to_conclusion_recovery"]["rate"] == 1.0
    assert structure["clue_to_conclusion_recovery"]["unreferenced"] == []


def test_golden_set_quant_snapshot_is_stable() -> None:
    metrics = _load_metrics_module()
    manifest = json.loads(
        (ROOT / "data/golden/stories/manifest.json").read_text(encoding="utf-8")
    )
    golden_story = manifest["golden_story"]
    module_path = Path(golden_story["module_path"])
    golden_paths = [
        Path("data/golden/stories") / item["path"] for item in manifest["items"]
    ]
    report = metrics.build_report(module_path, golden_paths)
    saved = json.loads(
        (ROOT / golden_story["quant_report"]).read_text(encoding="utf-8")
    )
    # 故事文本、结构或指标实现变化必须显式刷新快照，避免静默漂移。
    assert report == saved
    assert report["schema_version"] == "story_quant.v1"
    assert set(report["golden_runs"]) == {
        "the_sleepless_castle_room104",
        "the_sleepless_castle_room3",
        "the_sleepless_castle_room5",
        "the_sleepless_castle_20261216",
    }
    assert report["reader_behavior_layer"]["available"] is False
    assert "4/4" in report["reader_behavior_layer"]["internal_proxies"][
        "historical_runs_completed"
    ]
    # 黄金集历史偏差保持可见，不被静默抹平。
    room104 = report["golden_runs"]["the_sleepless_castle_room104"]
    assert room104["observed"]["ai_messages_per_narrative_max"] == 6
    assert room104["structure"]["vad"]["flat"] is True
    room3 = report["golden_runs"]["the_sleepless_castle_room3"]
    assert room3["observed"]["ai_messages_per_narrative_max"] == 1
    assert room3["structure"]["vad"]["flat"] is False
