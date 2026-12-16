"""黑鸦堡的雨夜作为故事 Agent 金故事黄金集的结构与回归基线检查。"""

from __future__ import annotations

import json
from pathlib import Path

from app.application.story_eval_service import golden_report, module_graph_report

ROOT = Path(__file__).resolve().parents[1]
STORIES = ROOT / "data" / "golden" / "stories"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_blackrook_golden_story_manifest_points_to_existing_artifacts() -> None:
    manifest = _load(STORIES / "manifest.json")
    story = manifest.get("golden_story") or {}
    assert story["id"] == "the_sleepless_castle"
    assert story["role"] == "canonical_golden_story"
    assert story["module_id"] == "the_sleepless_castle"
    assert story["preferred_run_id"] == "the_sleepless_castle_room3"
    for key in ("module_path", "story_bible", "quant_report", "test_inputs"):
        assert (ROOT / story[key]).exists(), f"{key} 文件不存在：{story[key]}"
    preferred = [
        item for item in manifest["items"] if item.get("preferred") is True
    ]
    assert [item["id"] for item in preferred] == [story["preferred_run_id"]]
    assert all(item["module_id"] == "the_sleepless_castle" for item in manifest["items"])
    assert len(manifest["items"]) >= 3


def test_blackrook_module_is_structurally_golden() -> None:
    manifest = _load(STORIES / "manifest.json")
    story = manifest["golden_story"]
    module = _load(ROOT / story["module_path"])
    graph = module_graph_report(module)
    assert graph["status"] == "pass"
    assert graph["node_count"] == 5
    assert graph["ending_count"] == 9
    assert graph["guaranteed_endings"] == ["ending_lost"]
    assert graph["default_endings"] == ["ending_cost"]
    assert module["preset_tier"] == "full"
    pregens = {
        path.stem
        for path in (ROOT / "app/content/packs/core_coc7e/pregens").glob("*.json")
    }
    assert {"william_harper", "ada_morrow", "lucas_fenn", "mara_voss"} <= pregens


def test_blackrook_golden_runs_keep_history_and_preferred_baseline() -> None:
    manifest = _load(STORIES / "manifest.json")
    for item in manifest["items"]:
        golden = _load(STORIES / item["path"])
        assert golden["schema_version"] == "story_golden.v1"
        assert golden["source"]["module_id"] == "the_sleepless_castle"
        assert golden["expectations"]["completed"] is True
        report = golden_report(golden)
        # 黄金集保存历史事件流：偏差必须记录，而不是改写历史。
        assert golden["observed"]["quality_flags"]
        assert report["kind"] == "golden"
        assert report["historical"] is True
    preferred = _load(STORIES / "the_sleepless_castle_room3.json")
    assert preferred["expectations"]["ending_id"] == "ending_lost"
    assert "AI 每轮最多 1 条" not in preferred["observed"]["quality_flags"]
    room104 = _load(STORIES / "the_sleepless_castle_room104.json")
    assert max(room104["observed"]["ai_messages_per_narrative"]) == 6
    assert "存在一回合多个 AI 发言：最多 6 条" in room104["observed"]["quality_flags"]
    assert room104["review"]["method"]
