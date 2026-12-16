"""分层故事生成流水线：阶段顺序、上游注入、单阶段重试与 trace。"""

from __future__ import annotations

import copy

from app.application.story_pipeline_service import (
    StoryPipelineError,
    StoryPipelineService,
)
from app.domain.story_blueprint import (
    STAGE_ORDER,
    project_blueprint_to_run_sheet,
    validate_blueprint,
)
from app.infrastructure.content.loader import ContentPackLoader


def _module_data() -> dict:
    return copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .module("the_sleepless_castle")
        .data
    )


def test_default_pipeline_runs_all_stages_with_trace_and_roundtrip() -> None:
    data = _module_data()
    blueprint = StoryPipelineService().run(
        run_sheet=data, source="preset", status="approved"
    )
    trace = blueprint["pipeline_trace"]
    assert [item["stage"] for item in trace] == list(STAGE_ORDER)
    assert all(item["status"] == "ok" and item["attempts"] == 1 for item in trace)
    assert trace[0]["input_stages"] == []
    assert trace[-1]["input_stages"] == list(STAGE_ORDER[:-1])
    for item in trace:
        stage = item["stage"]
        assert item["output_hash"] == blueprint["stages"][stage]["content_hash"]
        assert item["input_hash"]
    assert validate_blueprint(blueprint) == []
    assert project_blueprint_to_run_sheet(blueprint) == data


def _valid_stage_content(stage: str) -> dict:
    return {
        "theme": {"title": "T", "premise": "P", "opening": "O"},
        "world": {"worldbook": []},
        "characters": {"npcs": []},
        "outline": {"key_nodes": [{"id": "n1", "title": "N", "links": []}]},
        "scene_cards": {"cards": []},
        "prose": {"drafts": []},
    }[stage]


def test_pipeline_injects_upstream_and_retries_only_failed_stage() -> None:
    calls: dict[str, int] = {stage: 0 for stage in STAGE_ORDER}
    seen_upstream: dict[str, dict] = {}

    def handler(stage: str):
        def run(upstream: dict, request: dict) -> dict:
            calls[stage] += 1
            seen_upstream[stage] = copy.deepcopy(upstream)
            if stage == "outline" and calls[stage] == 1:
                raise ValueError("第一次生成失败")
            content = _valid_stage_content(stage)
            content["index"] = STAGE_ORDER.index(stage) + 1
            if stage == "world":
                content["from_theme"] = upstream["theme"]["index"]
            return content

        return run

    pipeline = StoryPipelineService(
        max_attempts=2,
        handlers={stage: handler(stage) for stage in STAGE_ORDER},
    )
    blueprint = pipeline.run(
        run_sheet=_module_data(), source="generated", status="draft"
    )
    trace = blueprint["pipeline_trace"]
    assert calls["theme"] == 1
    assert calls["world"] == 1
    assert calls["outline"] == 2
    assert calls["prose"] == 1
    assert seen_upstream["world"]["theme"]["index"] == 1
    assert seen_upstream["outline"]["world"]["index"] == 2
    assert seen_upstream["outline"]["world"]["from_theme"] == 1
    assert seen_upstream["prose"]["outline"]["index"] == 4
    outline_trace = next(item for item in trace if item["stage"] == "outline")
    assert outline_trace["attempts"] == 2
    assert outline_trace["status"] == "ok"
    assert outline_trace["error"] == ""
    assert outline_trace["retry_errors"]
    assert all(
        item["attempts"] == 1 for item in trace if item["stage"] != "outline"
    )
    # 下游用第二次成功的 outline 产物，不受失败尝试污染。
    assert blueprint["stages"]["outline"]["content"]["index"] == 4
    assert blueprint["stages"]["world"]["content"]["index"] == 2
    assert blueprint["stages"]["world"]["content"]["from_theme"] == 1


def test_pipeline_failure_reports_stage_and_keeps_blueprint_hash_stable() -> None:
    def bad_world(upstream: dict, request: dict) -> dict:
        raise ValueError("world broken")

    handlers = {
        stage: (lambda upstream, request, _stage=stage: _valid_stage_content(_stage))
        for stage in STAGE_ORDER
    }
    handlers["world"] = bad_world
    pipeline = StoryPipelineService(max_attempts=2, handlers=handlers)
    try:
        pipeline.run(run_sheet=_module_data())
        assert False, "pipeline should fail"
    except StoryPipelineError as exc:
        assert exc.code == "STORY_PIPELINE_STAGE_FAILED"
        assert exc.stage == "world"
        assert "world broken" in str(exc)

    # 内容相同、trace elapsed 不同时 blueprint_hash 保持稳定（trace 是诊断字段）。
    ticks = iter([0.0, 1.0] + [float(i) for i in range(20)])
    pipeline_a = StoryPipelineService(clock=lambda: next(ticks))
    blueprint_a = pipeline_a.run(
        run_sheet=_module_data(), source="preset", status="approved"
    )
    ticks_b = iter([10.0, 12.0] + [float(i) for i in range(20, 40)])
    pipeline_b = StoryPipelineService(clock=lambda: next(ticks_b))
    blueprint_b = pipeline_b.run(
        run_sheet=_module_data(), source="preset", status="approved"
    )
    assert blueprint_a["pipeline_trace"][0]["elapsed_ms"] != (
        blueprint_b["pipeline_trace"][0]["elapsed_ms"]
    )
    assert blueprint_a["blueprint_hash"] == blueprint_b["blueprint_hash"]
