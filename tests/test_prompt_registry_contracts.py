"""P1-3 Prompt 模板版本/hash、上下文裁剪契约、黄金快照与用量归因。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from app.application.context_service import ContextService
from app.application.llm_usage_service import (
    list_llm_usage_records,
    prompt_usage_summary,
    record_llm_usage,
)
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.prompt_context import compact_user_context, prepare_llm_user_context
from app.domain.prompt_registry import (
    PROMPT_TEMPLATES,
    get_prompt_template,
    host_prompt_agent,
    host_prompt_template_id,
    list_prompt_templates,
    prompt_call_metadata,
    prompt_hash_for_messages,
    render_prompt_template,
)
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.session import db_session
from app.infrastructure.llm import openai_compat
from app.infrastructure.llm.openai_compat import (
    SYSTEM_PROMPT,
    _user_context,
    build_system_prompt_with_sections,
)

GOLDEN = Path(__file__).resolve().parents[1] / "data" / "golden" / "prompt" / "prompt_context_golden.json"


def test_prompt_registry_templates_versions_and_hashes_are_stable() -> None:
    templates = list_prompt_templates()
    ids = {item["template_id"] for item in templates}
    assert {
        "host_agent.system",
        "host_agent.kp_ooc",
        "host_agent.story_prep",
        "story_generation.draft",
        "story_generation.stage.system",
    } <= ids
    for item in templates:
        assert item["version"]
        assert len(item["hash"]) == 64
        assert item["chars"] > 0
    # 同一模板 hash 可重复读取且与注册表一致。
    for template_id in ids:
        first = get_prompt_template(template_id)
        second = get_prompt_template(template_id)
        assert first.hash == second.hash
        assert first.hash == PROMPT_TEMPLATES[template_id].hash
    assert SYSTEM_PROMPT == get_prompt_template("host_agent.system").text
    assert "__GM__" not in SYSTEM_PROMPT.replace("__GM__", "GM", 1).replace(
        "__GM__", "GM"
    )
    assert host_prompt_template_id("plan") == "host_agent.system"
    assert host_prompt_template_id("kp_ooc") == "host_agent.kp_ooc"
    assert host_prompt_template_id("story_prep") == "host_agent.story_prep"
    assert host_prompt_agent("plan") == "host_agent"
    assert host_prompt_agent("kp_ooc") == "kp_ooc_agent"


def test_prompt_template_render_and_call_metadata_contract() -> None:
    assert render_prompt_template(
        "host_agent.kp_ooc", GM="KP", PREP_NOTE=""
    ) == render_prompt_template("host_agent.kp_ooc", GM="KP", PREP_NOTE="")
    assert "__GM__" not in render_prompt_template(
        "host_agent.kp_ooc", GM="KP", PREP_NOTE="准备阶段；"
    )
    assert "准备阶段；" in render_prompt_template(
        "host_agent.kp_ooc", GM="KP", PREP_NOTE="准备阶段；"
    )
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": '{"phase":"plan"}'},
    ]
    meta = prompt_call_metadata(
        template_id="host_agent.system",
        messages=messages,
        agent="host_agent",
        phase="plan",
        model="deepseek-flash",
        budget={"max_tokens": 1024, "estimated_prompt_tokens": 321},
    )
    assert meta["template_id"] == "host_agent.system"
    assert meta["template_version"] == "v1"
    assert meta["template_hash"] == get_prompt_template("host_agent.system").hash
    assert meta["prompt_hash"] == prompt_hash_for_messages(messages)
    assert len(meta["prompt_hash"]) == 64
    assert meta["agent"] == "host_agent"
    assert meta["phase"] == "plan"
    assert meta["model"] == "deepseek-flash"
    assert meta["budget"] == {
        "max_tokens": 1024,
        "estimated_prompt_tokens": 321,
    }
    changed = prompt_call_metadata(
        template_id="host_agent.system",
        messages=[messages[0], {"role": "user", "content": '{"phase":"narrate"}'}],
        agent="host_agent",
        phase="plan",
        model="deepseek-flash",
    )
    assert changed["prompt_hash"] != meta["prompt_hash"]


def test_golden_compacted_context_snapshot_and_hidden_contract() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    # 用黄金输入重建同一裁剪结果；黄金文件记录的是序列化前纯函数输出。
    context = {
        "phase": "plan",
        "mode": "action",
        "play_mode": "investigation",
        "character_visibility": "hidden",
        "title": "潮汐钟楼",
        "context_meta": {"ruleset_id": "custom_d100"},
        "scene_keyframe": {"key": "drop"},
        "combat": {"active": False},
        "story_package": {"id": "pkg"},
        "narrative_signals": {"x": 1},
        "style_guide": {"tone": "dark"},
        "worldbook": [{"text": "x"}],
        "retrieval": {"items": []},
        "narration_revision": {},
        "perspective_keyframe": {},
        "narration_swipe": {},
        "run_sheet": {"id": "secret"},
        "player_intent": {"label": "investigate"},
        "scene_pressure": "normal",
        "keeper": {"id": "x"},
        "module": {
            "id": "m1",
            "story_tags": ["ocean"],
            "story_source": "generated",
            "title": "灯塔",
        },
        "world": {
            "current_node": {"id": "kn_01", "title": "铁门"},
            "opening": "开场白",
            "premise": "重复梗概",
        },
        "story_bible": {"premise": "灯塔失踪案", "remaining_beats": ["日志"]},
        "ruleset": {
            "id": "custom_d100",
            "system_prompt": "规则片段",
            "agent_background": "bg",
            "tool_catalog": [],
            "license": {"name": "CC"},
        },
        "required_facts": [
            {"text": "已成立", "recalled": True},
            {"text": "待查", "recalled": False},
        ],
        "messages": [{"role": "assistant", "text": "你们来到灯塔。"}],
        "memory": {
            "hierarchical": {"layers": {}},
            "summaries": [
                {"kind": "small", "text": "摘要"},
                {"kind": "big", "text": "大摘要", "evidence": ["x"]},
            ],
        },
        "character": {
            "name": "林默",
            "occupation": "调查员",
            "background": "秘密背景文本",
            "secret_line": "我曾在灯塔下埋了一个人",
            "hp": 12,
        },
        "party": [
            {
                "name": "林默",
                "occupation": "调查员",
                "secret_line": "我曾在灯塔下埋了一个人",
            }
        ],
        "state": {"play_mode": "investigation", "clues": ["clue_01"]},
    }
    hidden = prepare_llm_user_context(
        context,
        play_mode="investigation",
        story_injection="none",
        hidden_terms=["我曾在灯塔下埋了一个人", "秘密背景文本"],
    )
    assert hidden == golden["expected"]
    serialized = json.dumps(hidden, ensure_ascii=False)
    assert "我曾在灯塔下埋了一个人" not in serialized
    assert "秘密背景文本" not in serialized
    assert "林默" in serialized and "调查员" in serialized
    assert "secret_line" not in serialized and "background" not in serialized
    # 饰演/可见模式保留角色私有字段。
    visible = prepare_llm_user_context(
        context, play_mode="roleplay", story_injection="story_agent"
    )
    assert visible["character"]["secret_line"] == "我曾在灯塔下埋了一个人"
    assert visible["character"]["background"] == "秘密背景文本"
    # 饰演但策略为 kp（不注入主持 Agent）时仍隐藏。
    kp_hidden = prepare_llm_user_context(
        context, play_mode="roleplay", story_injection="kp"
    )
    assert "secret_line" not in kp_hidden["character"]
    assert "background" not in kp_hidden["character"]


def test_context_service_investigation_hides_private_character_before_payload() -> None:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    secret = "验收机密暗线：绝不可进入主持提示"
    background = "验收机密背景：旧灯塔事故"
    sheet = ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    sheet = json.loads(json.dumps(sheet, ensure_ascii=False))
    sheet["name"] = "林默"
    sheet["occupation"] = "海事调查员"
    sheet["secret_line"] = secret
    sheet["background"] = background
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode="investigation",
            tags=["ocean", "investigation", "dark"],
            time_target_min=30,
            adventure="雨夜旧码头连续有人失踪，调查者要查清真相",
            character={"source": "inline", "sheet": sheet},
        )
    )
    from app.infrastructure.db.repository import GameRepository

    repo = GameRepository()
    service = ContextService(repo)
    with db_session() as session:
        room = repo.get_room(session, room_id)
        context = service.build(
            session,
            room,
            "action",
            "我检查灯塔控制室",
            phase="plan",
            viewer_profile_id=profile["id"],
        )
    assert context["play_mode"] == "investigation"
    assert context["character_visibility"] == "hidden"
    assert context["character"]["name"] == "林默"
    assert "secret_line" not in context["character"]
    assert "background" not in context["character"]
    payload = _user_context(context)
    serialized = json.dumps(payload, ensure_ascii=False)
    assert secret not in serialized
    assert background not in serialized
    assert "林默" in serialized
    assert "调查员" in serialized


def test_openai_compat_request_records_prompt_hash_agent_phase_model_budget(
    monkeypatch,
) -> None:
    real_client = httpx.Client
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": '{"narration":"雨停了。"}'}}],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 4,
                    "total_tokens": 16,
                },
            },
        )

    monkeypatch.setattr(
        openai_compat.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    context = {
        "phase": "narrate",
        "title": "灯塔",
        "ruleset": {
            "id": "custom_d100",
            "system_prompt": "规则片段",
            "tool_catalog": [],
        },
        "world": {"title": "灯塔"},
    }
    result = openai_compat.OpenAICompatibleClient().respond(context)
    assert result.narration == "雨停了。"
    assert captured and captured[0]["messages"]
    sent_messages = captured[0]["messages"]
    record = next(
        item
        for item in list_llm_usage_records(purpose="gm:narrate", limit=20)
        if item["purpose"] == "gm:narrate"
    )
    meta = record["metadata"]
    assert meta["template_id"] == "host_agent.system"
    assert meta["template_version"] == "v1"
    assert meta["template_hash"] == get_prompt_template("host_agent.system").hash
    assert meta["prompt_hash"] == prompt_hash_for_messages(sent_messages)
    assert meta["agent"] == "host_agent"
    assert meta["phase"] == "narrate"
    assert meta["model"] == settings.deepseek_model
    assert meta["budget"]["max_tokens"] == settings.llm_narrate_max_tokens
    assert meta["budget"]["estimated_prompt_tokens"] > 0
    assert result.meta["prompt_audit"]["prompt_hash"] == meta["prompt_hash"]


def test_quality_platform_prompt_registry_and_usage_attribution(client) -> None:
    registry_response = client.get("/api/v1/quality-platform/prompts")
    assert registry_response.status_code == 200
    registry = registry_response.json()
    assert registry["schema_version"] == "prompt_registry.v1"
    assert any(
        item["template_id"] == "host_agent.system" for item in registry["templates"]
    )
    meta = prompt_call_metadata(
        template_id="host_agent.system",
        messages=[
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "{}"},
        ],
        agent="host_agent",
        phase="plan",
        model="deepseek-flash",
        budget={"max_tokens": 512, "estimated_prompt_tokens": 200},
    )
    record_llm_usage(
        purpose="gm:plan",
        model="deepseek-flash",
        usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        metadata=meta,
    )
    response = client.get(
        "/api/v1/quality-platform/prompt-usage", params={"purpose": "gm:plan"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "prompt_usage.v1"
    assert payload["summary"]["records"] == 1
    assert payload["summary"]["total_tokens"] == 120
    assert payload["by_agent_phase"]["host_agent:plan"]["records"] == 1
    assert any(
        key.startswith("host_agent.system@v1#")
        for key in payload["by_template"]
    )
    assert payload["records"][0]["template_id"] == "host_agent.system"
    assert payload["records"][0]["prompt_hash"] == meta["prompt_hash"]
    assert payload["records"][0]["budget"]["max_tokens"] == 512
    summary = prompt_usage_summary(purpose="gm:plan")
    assert summary["summary"]["total_tokens"] == 120


def test_story_stage_llm_records_prompt_metadata(monkeypatch) -> None:
    from app.application import story_stage_llm_service as stage_module

    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"premise":"雾港失踪案","opening":"雨夜码头。"}'
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 10,
                    "total_tokens": 60,
                },
            },
        )

    monkeypatch.setattr(
        stage_module.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    llm = stage_module.StoryStageLLM(model="deepseek-flash")
    result = llm.generate_stage(
        "theme",
        {},
        {
            "ruleset_id": "custom_d100",
            "play_mode": "investigation",
            "adventure": "雨夜码头失踪案",
        },
        fallback={},
    )
    assert result["premise"] == "雾港失踪案"
    record = next(
        item
        for item in list_llm_usage_records(purpose="story_stage:theme", limit=10)
        if item["purpose"] == "story_stage:theme"
    )
    meta = record["metadata"]
    assert meta["template_id"] == "story_generation.stage.system"
    assert meta["template_version"] == "v1"
    assert len(meta["prompt_hash"]) == 64
    assert meta["agent"] == "story_generation_agent"
    assert meta["phase"] == "story_stage:theme"
    assert meta["model"] == "deepseek-flash"
    assert meta["budget"]["max_tokens"] == settings.story_pipeline_max_tokens
    assert meta["budget"]["estimated_prompt_tokens"] > 0
