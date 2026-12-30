"""P2 演进：LLM 评审闭环、阶段缓存、默认策略与异步预生成。"""

from __future__ import annotations

import copy
import time

from support import inline_character
from app.application.story_generator_service import (
    StoryGeneratorService,
    should_use_layered_story,
)
from app.application.story_pipeline_service import (
    StageCache,
    StoryPipelineService,
)
from app.application.story_review_service import (
    StoryReviewService,
    parse_llm_review_content,
)


def _generated_story() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def test_review_closure_records_llm_issues_and_failure_warning() -> None:
    story = _generated_story()

    def fake_review(payload: dict) -> dict:
        assert payload["stage"] == "review"
        return {
            "issues": [
                {
                    "dimension": "plot",
                    "code": "thin_midpoint",
                    "severity": "warning",
                    "detail": "中段冲突偏薄",
                }
            ]
        }

    reviewed = StoryReviewService().review_story(
        story, llm_call=fake_review, use_llm=True
    )
    assert reviewed["llm_review_used"] is True
    assert reviewed["llm_review_status"] == "used"
    assert [item["code"] for item in reviewed["llm_issues"]] == [
        "llm.thin_midpoint"
    ]
    assert reviewed["soft_review_hints"] == ["中段冲突偏薄"]
    assert reviewed["ok"] is True

    # 空正文/解析失败只产生软 warning，不阻断确定性硬门槛。
    def broken_review(payload: dict) -> dict:
        parse_llm_review_content("")
        return {}

    failed = StoryReviewService().review_story(
        story, llm_call=broken_review, use_llm=True
    )
    assert failed["ok"] is True
    assert failed["error_count"] == 0
    assert failed["llm_review_used"] is False
    assert failed["llm_review_status"] == "failed"
    assert any(
        item["code"] == "llm.review_failed" and item["severity"] == "warning"
        for item in failed["llm_issues"]
    )
    assert any(
        item["code"] == "llm.review_failed" for item in failed["issues"]
    )


def test_review_closure_default_unavailable_and_parse_helpers(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_review_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "mock")
    reviewed = StoryReviewService().review_story(_generated_story())
    assert reviewed["ok"] is True
    assert reviewed["llm_review_used"] is False
    assert reviewed["llm_review_status"] == "unavailable"
    assert any(
        item["code"] == "llm.review_unavailable" for item in reviewed["llm_issues"]
    )

    parsed = parse_llm_review_content('前缀 {"issues":[]} 后缀')
    assert parsed == {"issues": []}
    for bad in ("", "没有 JSON", "[1,2]"):
        try:
            parse_llm_review_content(bad)
            assert False, f"should reject: {bad!r}"
        except ValueError:
            pass


def test_review_closure_records_revision_diff_and_protects_core() -> None:
    story = _generated_story()
    calls = {"review": 0}

    def fake_llm(payload: dict) -> dict:
        if payload.get("stage") == "review":
            calls["review"] += 1
            if calls["review"] == 1:
                return {
                    "issues": [
                        {
                            "dimension": "characters",
                            "code": "need_soft_fix",
                            "severity": "warning",
                            "detail": "主主题可以更聚焦",
                        }
                    ]
                }
            return {"issues": []}
        if payload.get("stage") == "revision":
            return {
                "updates": {
                    "controlling_idea": "修订后的主题：真相与代价",
                    "dramatic_question": "修订后的戏剧问题",
                    "npc_profiles": [
                        {
                            "id": story["npcs"][0]["id"],
                            "desire": "修订后的欲望",
                        }
                    ],
                }
            }
        return {}

    revised = StoryReviewService().review_and_revise_story(
        story, llm_call=fake_llm, max_revisions=1, use_llm=True
    )
    review = revised["story_review"]
    assert review["revision_count"] == 1
    assert review["llm_revision_used"] is True
    assert review["llm_issues"] is not None
    assert review["initial_llm_issues"]
    assert review["revision_diff"]
    first_diff = review["revision_diff"][0]
    assert "controlling_idea" in first_diff["changed_keys"]
    control_change = next(
        item
        for item in first_diff["diff"]
        if item["key"] == "controlling_idea"
    )
    assert control_change["before"] != control_change["after"]
    assert control_change["after"] == "修订后的主题：真相与代价"
    # 核心事实仍被保护。
    assert review["core_snapshot_protected"] is True
    assert revised["case_facts"] == story["case_facts"]
    assert revised["gm_truth"] == story["gm_truth"]


def _stage_content(stage: str) -> dict:
    return {
        "theme": {"title": "缓存标题", "premise": "P", "opening": "O"},
        "world": {"worldbook": []},
        "characters": {"npcs": []},
        "outline": {"key_nodes": [{"id": "n1", "title": "N", "links": []}]},
        "scene_cards": {"cards": []},
        "prose": {"drafts": []},
    }[stage]


def test_stage_cache_reuses_same_upstream_and_request_signature(tmp_path) -> None:
    from app.domain.story_blueprint import STAGE_ORDER
    from app.infrastructure.content.loader import ContentPackLoader

    data = copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .module("the_sleepless_castle")
        .data
    )
    calls = {stage: 0 for stage in STAGE_ORDER}

    def handlers_factory():
        def make(stage: str):
            def run(upstream: dict, request: dict) -> dict:
                calls[stage] += 1
                return _stage_content(stage)

            return run

        return {stage: make(stage) for stage in STAGE_ORDER}

    cache = StageCache()
    pipeline = StoryPipelineService(
        handlers=handlers_factory(), cache=cache, use_cache=True
    )
    first = pipeline.run(
        run_sheet=data, request_extra={"adventure": "同请求", "model": "m"}
    )
    assert all(item["cache_hit"] is False for item in first["pipeline_trace"])
    assert all(count == 1 for count in calls.values())

    second = pipeline.run(
        run_sheet=data, request_extra={"adventure": "同请求", "model": "m"}
    )
    assert all(item["cache_hit"] is True for item in second["pipeline_trace"])
    assert all(item["attempts"] == 0 for item in second["pipeline_trace"])
    assert all(count == 1 for count in calls.values())
    assert first["blueprint_hash"] == second["blueprint_hash"]

    # 请求签名变化 -> 全部缓存失效并重新调用。
    pipeline.run(
        run_sheet=data, request_extra={"adventure": "不同请求", "model": "m"}
    )
    assert all(count == 2 for count in calls.values())

    # 持久化缓存可在新实例中直接命中。
    path = tmp_path / "stage_cache.json"
    persisted = StageCache(path)
    pipeline_a = StoryPipelineService(
        handlers=handlers_factory(), cache=persisted, use_cache=True
    )
    pipeline_a.run(
        run_sheet=data, request_extra={"adventure": "落盘请求", "model": "m"}
    )
    calls_after_first = dict(calls)
    reloaded = StageCache(path)
    assert len(reloaded) >= len(STAGE_ORDER)
    pipeline_b = StoryPipelineService(
        handlers=handlers_factory(), cache=reloaded, use_cache=True
    )
    result = pipeline_b.run(
        run_sheet=data, request_extra={"adventure": "落盘请求", "model": "m"}
    )
    assert all(item["cache_hit"] is True for item in result["pipeline_trace"])
    assert calls == calls_after_first


def test_layered_default_policy_long_or_user_selected(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_pipeline_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_pipeline_llm_min_duration_min", 45)
    monkeypatch.setattr(settings, "story_pipeline_llm_short_story_override", False)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    assert should_use_layered_story(30) is False
    assert should_use_layered_story(45) is True
    assert should_use_layered_story(60) is True
    assert should_use_layered_story(30, user_choice=True) is True
    assert should_use_layered_story(90, user_choice=False) is False

    monkeypatch.setattr(settings, "story_pipeline_llm_enabled", False)
    assert should_use_layered_story(90) is False


def test_prefetch_generated_story_reused_on_start_and_short_policy_skips(
    monkeypatch,
) -> None:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_prefetch_service import StoryPrefetchService
    from app.config import settings
    from app.infrastructure.llm.mock import MockLLMClient

    monkeypatch.setattr(settings, "story_pipeline_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_prefetch_enabled", True)
    monkeypatch.setattr(settings, "story_pipeline_cache_enabled", False)
    monkeypatch.setattr(settings, "story_pipeline_llm_min_duration_min", 45)
    monkeypatch.setattr(settings, "story_pipeline_llm_short_story_override", False)

    original = StoryGeneratorService.generate_layered_story
    calls: list[dict] = []

    def fake_layered(self, **kwargs):
        calls.append(
            {
                "instantiate": kwargs.get("instantiate"),
                "blueprint_version": kwargs.get("blueprint_version"),
            }
        )
        kwargs.pop("force_layered", None)
        return original(
            self,
            llm_call=lambda stage, upstream, request: (
                {"title": "预生成分层标题"} if stage == "theme" else {}
            ),
            **kwargs,
        )

    monkeypatch.setattr(
        StoryGeneratorService, "generate_layered_story", fake_layered
    )
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    service = GameService(llm=MockLLMClient())

    # 30 分钟短局默认策略：不走分层 LLM，也不安排预生成。
    short_room = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character=inline_character(),
            time_target_min=30,
        )
    )
    RoomService().set_ready(short_room, profile["id"], True)
    short_result = service.maybe_prefetch_generated_story(short_room)
    assert short_result["scheduled"] is False
    assert short_result["reason"] == "policy_deterministic"
    StoryPrefetchService.clear(short_room)

    # 60 分钟长局：准备阶段后台预生成，开局直接复用。
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            character=inline_character(),
            time_target_min=60,
        )
    )
    RoomService().set_ready(room_id, profile["id"], True)
    # set_ready 会自动触发准备阶段预生成；再次调用预生成是幂等的。
    assert StoryPrefetchService.status(room_id).get("status") in {
        "running",
        "done",
    }
    scheduled = service.maybe_prefetch_generated_story(room_id)
    assert scheduled["scheduled"] is False
    from app.application.agent_job_service import AgentJobWorker

    assert AgentJobWorker().run_once() is True
    deadline = time.time() + 5
    while time.time() < deadline:
        if StoryPrefetchService.status(room_id).get("status") == "done":
            break
        time.sleep(0.02)
    assert StoryPrefetchService.status(room_id).get("status") == "done"
    assert len(calls) == 1

    service.start(room_id, profile_id=profile["id"])
    events = service.get_events(room_id)
    finalized = [event for event in events if event["type"] == "story.finalized"][-1]
    assert finalized["payload"]["prefetch_hit"] is True
    assert finalized["payload"]["prefetch_status"] == "hit"
    assert len(calls) == 1
    StoryPrefetchService.clear(room_id)


def test_experiment_metadata_and_rollback_recommendation() -> None:
    from datetime import datetime

    from app.application.flywheel_service import experiment_metadata
    from app.domain.story_flywheel import promotion_decision

    meta = experiment_metadata(
        tier="story_30", samples=3, baseline_path="data/golden/flywheel/v4_story_30.json"
    )
    assert meta["code_version"]
    assert meta["branch"]
    assert meta["provider"]
    assert meta["model"]
    assert meta["tier"] == "story_30"
    assert meta["samples"] == 3
    assert datetime.fromisoformat(meta["generated_at"])
    assert isinstance(meta["dirty"], bool)

    clean = {
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
        "story_planning_consistency_ok": True,
        "story_event_graph_orphans": 0,
        "story_review_error_count": 0,
        "story_review_ok": True,
        "completion_rate": 1.0,
    }
    regression = promotion_decision(
        clean, {"summary": clean}, {"regression": True, "reasons": ["回归"]}
    )
    assert regression["decision"] == "reject"
    assert regression["recommendation"] == "rollback"
    assert regression["rollback_recommended"] is True

    promote = promotion_decision(clean, {"summary": clean}, {"regression": False})
    assert promote["decision"] == "promote"
    assert promote["recommendation"] == "promote"
    assert promote["rollback_recommended"] is False


def test_layered_cache_signature_ignores_volatile_member_ids() -> None:
    cache = StageCache()
    calls: list[str] = []

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        calls.append(stage)
        if stage == "theme":
            return {"title": "缓存分层标题"}
        return {}

    base_kwargs = {
        "ruleset_id": "custom_d100",
        "ruleset_version": "1.0.0",
        "character_schema_version": "1.0",
        "tags": ["urban_legend", "investigation", "dark"],
        "difficulty": "standard",
        "duration_min": 30,
    }
    first = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        stage_cache=cache,
        character={
            "name": "记者",
            "occupation": "调查记者",
            "important_person": "失踪的守塔人",
            "_profile_id": 1,
            "_member_id": 11,
        },
        **base_kwargs,
    )
    first_calls = len(calls)
    assert first_calls >= 1
    second = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        stage_cache=cache,
        character={
            "name": "记者",
            "occupation": "调查记者",
            "important_person": "失踪的守塔人",
            "_profile_id": 2,
            "_member_id": 22,
        },
        **base_kwargs,
    )
    assert len(calls) == first_calls
    trace = second["blueprint"]["pipeline_trace"]
    assert all(item["cache_hit"] is True for item in trace)
    assert first["blueprint"]["stages"]["theme"]["content"]["title"] == "未命名故事"
    assert second["blueprint"]["stages"]["theme"]["content"]["title"] == "未命名故事"


def test_stage_llm_tracks_required_v4_field_coverage() -> None:
    from app.application.story_stage_llm_service import StoryStageLLM

    stage_llm = StoryStageLLM()
    payload = stage_llm._prompt_payload(
        "outline", {}, {"duration_min": 60}, {"key_nodes": []}
    )
    assert "key_nodes" in payload["required_shape"]["required_fields"]
    assert "clues" in payload["required_shape"]["required_fields"]
    assert "完整、紧凑地产出" in payload["rules"]
    assert stage_llm._max_tokens_for_stage("outline") >= 32768
    assert stage_llm._max_tokens_for_stage("theme") <= stage_llm._max_tokens_for_stage(
        "outline"
    )

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        if stage == "theme":
            return {"title": "字段观测标题"}
        if stage == "outline":
            return {
                "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
                "gm_truth": "真相",
                "key_nodes": [{"id": "n1", "title": "入口", "links": []}],
                "clues": [],
                "conclusions": [],
                "endings": [],
                "event_graph": [],
                "desire_conflict_events": [],
                "foreshadowing_records": [],
                "foreshadowing_plan": [],
                "timeline_anchors": [],
            }
        return {}

    story = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        model="fake-stage-model",
        ruleset_id="custom_d100",
        ruleset_version="1.0.0",
        character_schema_version="1.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=60,
        seed=11,
    )
    trace = {item["stage"]: item for item in story["blueprint"]["pipeline_trace"]}
    outline_stats = trace["outline"]["llm_fields"]
    assert outline_stats["required_fields"]
    assert outline_stats["required_returned"]
    assert outline_stats["required_returned_rate"] > 0
    assert "key_nodes" in outline_stats["required_returned"]
    theme_stats = trace["theme"]["llm_fields"]
    assert "title" not in theme_stats["required_fields"]
    assert "title" not in theme_stats["required_returned"]


def test_outline_normalizer_accepts_llm_compact_guidance_and_links() -> None:
    from app.domain.story_graph import normalize_generated_outline

    outline = {
        "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "入口",
                "links": {"to": "kn_02", "kind": "clue"},
                "required_facts": "调查者可在入口取得现场证物。",
                "guidance": "检查入口留下的痕迹。",
            },
            {
                "id": "kn_02",
                "title": "终局",
                "links": [],
                "required_facts": ["确认失踪者被转移。"],
                "guidance": {"story": "面对真相。"},
            },
        ],
        "clues": [],
        "conclusions": [],
        "endings": [],
    }
    normalized = normalize_generated_outline(outline)
    first = normalized["key_nodes"][0]
    assert isinstance(first["guidance"], dict)
    assert first["guidance"]["story"]
    assert isinstance(first["links"], list)
    assert first["links"][0]["to"] == "kn_02"


def test_outline_normalizer_coerces_compact_model_v4_schema() -> None:
    from app.domain.story_graph import normalize_generated_outline

    outline = {
        "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "入口",
                "links": [],
                "beats_required": ["抵达", "观察", "询问"],
                "pressure": "满潮倒计时逼近，气氛紧张",
                "recommended_capabilities": ["调查", "聆听", "观察"],
                "required_facts": ["调查者在入口取得现场证物。"],
                "guidance": {"story": "检查入口。"},
            },
            {
                "id": "kn_02",
                "title": "终局",
                "links": [],
                "beats_required": ["对质", "选择"],
                "pressure": "high",
                "recommended_capabilities": ["心理"],
                "required_facts": ["确认失踪者被转移。"],
                "guidance": "面对真相。",
            },
        ],
        "clues": [],
        "conclusions": [],
        "endings": [],
        "foreshadowing_records": [
            {
                "id": "f_knife",
                "signal": "缆桩刀痕",
                "plant_node": "kn_01",
                "advance_nodes": [],
                "payoff_node": "kn_02",
                "status": "active",
            }
        ],
        "foreshadowing_plan": [],
    }
    normalized = normalize_generated_outline(outline, ruleset_id="custom_d100")
    nodes = normalized["key_nodes"]
    assert nodes[0]["beats_required"] == 3
    assert nodes[0]["pressure"] == "high"
    assert all(
        isinstance(item, dict) and item.get("any_of")
        for item in nodes[0]["recommended_capabilities"]
    )
    skills = {
        req["skill"]
        for item in nodes[0]["recommended_capabilities"]
        for req in item["any_of"]
    }
    assert {"investigation", "listen", "spot_hidden"} <= skills
    assert nodes[0]["links"][0]["to"] == "kn_02"
    assert nodes[1]["links"] == []
    record = normalized["foreshadowing_records"][0]
    assert record["setup_node"] == "kn_01"
    assert record["expected_payoff_node"] == "kn_02"
    assert record["status"] == "planned"
    plan = {item["node_id"]: item["ops"] for item in normalized["foreshadowing_plan"]}
    assert any(op["op"] == "plant" for op in plan["kn_01"])
    assert any(op["op"] == "reveal" for op in plan["kn_02"])


def test_story_depth_handles_compact_string_sequence_values() -> None:
    from app.domain.story_depth import ensure_story_depth

    sheet = {
        "case_facts": {"subject": "失踪者", "place": "旧灯塔"},
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "入口",
                "links": [{"to": "kn_02", "kind": "clue"}],
                "required_facts": ["调查者取得现场证物。"],
                "guidance": {"story": "检查入口。"},
            },
            {
                "id": "kn_02",
                "title": "终局",
                "links": [],
                "required_facts": ["确认失踪者被转移。"],
                "guidance": {"story": "面对真相。"},
            },
        ],
        "sequences": [
            {
                "id": "seq_1",
                "node_ids": ["kn_01"],
                "entering_value": "起初",
                "leaving_value": "收紧",
            }
        ],
    }
    normalized = ensure_story_depth(sheet)
    card = normalized["key_nodes"][0]["scene_card"]
    assert isinstance(card["entering_value"], dict)
    assert isinstance(card["leaving_value"], dict)
