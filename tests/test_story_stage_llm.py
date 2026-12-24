"""逐阶段 LLM 故事生成：上游注入、白名单合并、阶段校验与重试。"""

from __future__ import annotations

import copy

from support import inline_character
from app.application.story_generator_service import StoryGeneratorService
from app.application.story_pipeline_service import (
    StoryPipelineError,
    StoryPipelineService,
)
from app.application.story_stage_llm_service import StoryStageLLM
from app.domain.story_blueprint import (
    STAGE_ORDER,
    validate_blueprint,
)
from app.infrastructure.content.loader import ContentPackLoader


def _layered_kwargs() -> dict:
    return {
        "ruleset_id": "custom_d100",
        "ruleset_version": "1.0.0",
        "character_schema_version": "1.0",
        "tags": ["urban_legend", "investigation", "dark"],
        "difficulty": "standard",
        "duration_min": 30,
        "seed": 17,
    }


def test_layered_story_calls_llm_per_stage_with_upstream_injection() -> None:
    seen: list[tuple[str, dict]] = []

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        seen.append((stage, copy.deepcopy(upstream)))
        if stage == "theme":
            return {"title": "分层生成标题", "unused_field": "ignored"}
        if stage == "world":
            return {
                "worldbook": [{"id": "wb_llm", "text": "由阶段模型补充的世界书条目。"}]
            }
        if stage == "outline":
            return {"narrative_signals": {"schema_version": "narrative_signals.v1"}}
        return {}

    story = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm, model="fake-stage-model", **_layered_kwargs()
    )
    assert [item[0] for item in seen] == [
        stage for stage in STAGE_ORDER if stage != "prose"
    ]
    upstream_by_stage = dict(seen)
    assert upstream_by_stage["theme"] == {}
    # 标题不由故事生成 Agent 产生，theme 阶段模型返回的 title 被忽略。
    assert upstream_by_stage["world"]["theme"]["title"] == "未命名故事"
    assert "outline" in upstream_by_stage["scene_cards"]
    assert "prose" not in upstream_by_stage["scene_cards"]
    blueprint = story["blueprint"]
    trace = blueprint["pipeline_trace"]
    assert len(trace) == len(STAGE_ORDER)
    assert all(item["status"] == "ok" and item["attempts"] == 1 for item in trace)
    assert all(item["model"] == "fake-stage-model" for item in trace)
    assert blueprint["stages"]["theme"]["content"]["title"] == "未命名故事"
    assert "title" not in blueprint["stages"]["theme"]["content"] or (
        blueprint["stages"]["theme"]["content"]["title"] != "分层生成标题"
    )
    # 白名单合并：不在允许字段中的模型输出被忽略，fallback 的其他字段保留。
    assert "unused_field" not in blueprint["stages"]["theme"]["content"]
    assert story["title"] == "未命名故事"
    assert story["ruleset"]["id"] == "custom_d100"
    assert story["worldbook"] == [
        {"id": "wb_llm", "text": "由阶段模型补充的世界书条目。"}
    ]
    assert story["outline" if "outline" in story else "key_nodes"]
    errors = [item for item in validate_blueprint(blueprint) if item["severity"] == "error"]
    assert errors == []


def test_world_stage_allows_and_requires_san_triggers() -> None:
    from app.application.story_stage_llm_service import STAGE_ALLOWED_FIELDS

    assert "san_triggers" in STAGE_ALLOWED_FIELDS["world"]
    stage_llm = StoryStageLLM()
    payload = stage_llm._prompt_payload(
        "world",
        {},
        {"tags": [], "ruleset_id": "coc7e", "duration_min": 30},
        {"san_triggers": [{"id": "s1", "node_id": "kn_01"}]},
    )
    assert "san_triggers" in payload["required_shape"]["required_fields"]
    assert "san_triggers" in payload["rules"]
    assert "san_triggers" in payload["instruction"]
    assert "failure_effect" in payload["instruction"]


def test_outline_stage_prompt_requires_conclusion_text() -> None:
    stage_llm = StoryStageLLM()
    payload = stage_llm._prompt_payload(
        "outline",
        {},
        {"tags": [], "ruleset_id": "coc7e", "duration_min": 30},
        {},
    )
    rules = payload["rules"]
    assert "结论只保留 id/text/" in rules
    assert "每条结论必须有非空 text" in rules
    assert "每条结论必须写非空 text" in payload["instruction"]


def test_stage_llm_invalid_output_retries_only_that_stage() -> None:
    base = StoryGeneratorService().generate(**_layered_kwargs())
    fallback_blueprint = StoryGeneratorService().generate_layered_story(
        **_layered_kwargs()
    )["blueprint"]
    fallbacks = {
        stage: artifact["content"]
        for stage, artifact in fallback_blueprint["stages"].items()
    }
    calls = {"world": 0}

    def flaky_call(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "world":
            calls["world"] += 1
            if calls["world"] == 1:
                return {"worldbook": "不是数组"}
            return {"worldbook": [{"id": "wb_ok", "text": "第二次成功的世界书。"}]}
        if stage == "theme":
            return {"title": "重试测试标题"}
        return {}

    stage_llm = StoryStageLLM(call_llm=flaky_call, model="fake")
    pipeline = StoryPipelineService(max_attempts=2)
    blueprint = pipeline.run(
        run_sheet=base,
        source="generated",
        status="approved",
        handlers=stage_llm.handlers(fallbacks),
        request_extra={"tags": _layered_kwargs()["tags"]},
    )
    trace = {item["stage"]: item for item in blueprint["pipeline_trace"]}
    assert calls["world"] == 2
    assert trace["world"]["attempts"] == 2
    assert trace["world"]["status"] == "ok"
    assert trace["world"]["retry_errors"]
    assert all(
        item["attempts"] == 1 for name, item in trace.items() if name != "world"
    )
    assert blueprint["stages"]["world"]["content"]["worldbook"] == [
        {"id": "wb_ok", "text": "第二次成功的世界书。"}
    ]

    # 始终非法则阶段失败，错误带阶段名。
    def bad_call(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "theme":
            return {"title": "坏标题"}  # fallback 可补齐，不会失败
        if stage == "world":
            return {"worldbook": "仍然不是数组"}
        return {}

    failing = StoryPipelineService(max_attempts=2)
    try:
        failing.run(
            run_sheet=base,
            source="generated",
            status="approved",
            handlers=StoryStageLLM(call_llm=bad_call, model="fake").handlers(fallbacks),
        )
        assert False, "invalid stage should fail pipeline"
    except StoryPipelineError as exc:
        assert exc.code == "STORY_PIPELINE_STAGE_FAILED"
        assert exc.stage == "world"


def test_generate_layered_story_with_instantiate_and_version() -> None:
    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "theme":
            return {"title": "实例化分层标题"}
        return {}

    story = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        instantiate=True,
        blueprint_version=3,
        **_layered_kwargs(),
    )
    assert "instance" in story
    assert story["instance"]["id"]
    blueprint = story["blueprint"]
    assert blueprint["blueprint_version"] == 3
    assert blueprint["stages"]["theme"]["content"]["title"] == "未命名故事"
    from app.domain.story_blueprint import check_projection_drift

    assert check_projection_drift(blueprint, story) == []
    assert story["opening"].endswith(("？", "?")) or "本局细节" in story["opening"]


def test_generated_room_finalize_uses_layered_llm_when_enabled(monkeypatch) -> None:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.domain.story_blueprint import check_projection_drift
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            character=inline_character(),
            tags=["urban_legend", "investigation", "dark"],
            # 30 分钟短局默认走确定性 fallback；本测试显式选择分层 LLM。
            story_pipeline_llm=True,
        )
    )
    service = GameService()
    original = service.story_generator.generate_layered_story

    def fake_layered(**kwargs):
        return original(
            llm_call=lambda stage, upstream, request: (
                {"title": "最终分层标题"} if stage == "theme" else {}
            ),
            **kwargs,
        )

    monkeypatch.setattr(
        service.story_generator, "generate_layered_story", fake_layered
    )
    monkeypatch.setattr(settings, "story_pipeline_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        run_sheet = dict(room.run_sheet_json or {})
    blueprint = run_sheet["blueprint"]
    assert blueprint["status"] == "approved"
    assert blueprint["blueprint_version"] == 2
    assert blueprint["stages"]["theme"]["content"]["title"] == "未命名故事"
    assert blueprint["pipeline_trace"]
    assert check_projection_drift(blueprint, run_sheet) == []


def test_prose_stage_runs_llm_only_when_enabled(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_pipeline_prose_llm_enabled", True)
    seen: list[str] = []

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        seen.append(stage)
        return {}

    StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm, model="fake-stage-model", **_layered_kwargs()
    )
    assert "prose" in seen
