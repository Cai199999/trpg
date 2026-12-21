"""Stage 2：StoryPackage 只读契约、配置隔离与故事筹备 LLM 助手。"""

from __future__ import annotations

import copy
from typing import Any

from app.application.agent_registry import get_agent
from app.application.context_service import ContextService
from app.application.flywheel_service import experiment_metadata
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_prep_service import StoryPrepService
from app.application.story_generator_service import StoryGeneratorService
from app.config import settings
from app.domain.session_overlay import effective_run_sheet, record_runtime_node
from app.domain.story_package import (
    STORY_PACKAGE_SCHEMA_VERSION,
    build_story_package,
    host_story_package_view,
)
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.openai_compat import (
    OpenAICompatibleClient,
    _user_context,
    build_system_prompt,
)


def _custom_room() -> tuple[int, dict, Any]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=False,
            visibility="public",
        )
    )
    return room_id, profile, None


def _story_package_context() -> dict[str, Any]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        context = ContextService(repo).build(
            session,
            room,
            "action",
            "我检查灯塔的门锁",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            viewer_profile_id=profile["id"],
        )
    return context


def test_story_package_contract_is_readonly_and_excludes_runtime_overlay() -> None:
    context = _story_package_context()
    package = context["story_package"]
    assert package["schema_version"] == STORY_PACKAGE_SCHEMA_VERSION
    assert package["readonly"] is True
    assert package["key_nodes"]
    assert package["clues"]
    assert package["endings"]
    assert context["session_overlay"]["dynamic_nodes"] == 0

    prompt = build_system_prompt(context)
    assert "StoryPackage v1（故事生成 Agent 只读输入）" in prompt
    assert "只读消费，不得改写 StoryPackage" in prompt
    assert "story_package" not in _user_context(context)

    run_sheet = {
        "id": "pkg-test",
        "title": "灯塔测试",
        "key_nodes": [
            {"id": "n1", "title": "入口", "summary": "起点", "links": []},
            {
                "id": "dynamic__n1__1",
                "kind": "dynamic",
                "title": "临时屋顶",
                "summary": "运行期新增",
                "links": [{"to": "n1", "kind": "clue"}],
            },
        ],
        "clues": [],
        "npcs": [],
        "endings": [
            {"id": "preset_end", "title": "预设结局", "summary": "预设", "kind": "preset"},
            {"id": "ending_generated", "kind": "generated", "summary": "运行期兜底"},
        ],
        "blueprint": {"schema_version": "story_blueprint.v1", "stages": {}},
    }
    package = build_story_package(run_sheet, source="generated")
    assert [node["id"] for node in package["key_nodes"]] == ["n1"]
    assert all(node["id"] != "ending_generated" for node in package["endings"])
    assert package["source"] == "generated"
    state: dict[str, Any] = {}
    record_runtime_node(
        state,
        kind="dynamic",
        node=run_sheet["key_nodes"][1],
        source_id="n1",
        link={"to": "dynamic__n1__1", "kind": "dynamic"},
    )
    effective = effective_run_sheet(run_sheet, state)
    assert any(node["id"] == "dynamic__n1__1" for node in effective["key_nodes"])
    # 构建 StoryPackage 不反向修改正史 run_sheet。
    assert [node["id"] for node in run_sheet["key_nodes"]] == [
        "n1",
        "dynamic__n1__1",
    ]
    assert host_story_package_view(package)["contract"]["readonly"] is True


def test_generation_and_host_configuration_are_explicit(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "story_generation_model", "story-gen-model")
    monkeypatch.setattr(settings, "host_agent_model", "host-model")
    monkeypatch.setattr(settings, "story_prep_model", "prep-model")
    monkeypatch.setattr(settings, "llm_plan_model", "")
    monkeypatch.setattr(settings, "llm_narrate_model", "")
    monkeypatch.setattr(settings, "story_generation_prompt_version", "sg-v2")
    monkeypatch.setattr(settings, "host_agent_prompt_version", "host-v2")
    client = OpenAICompatibleClient()
    assert client._model_for_phase("plan") == "host-model"
    assert client._model_for_phase("narrate") == "host-model"
    assert client._model_for_phase("story_prep") == "prep-model"
    meta = experiment_metadata(tier="story_30", samples=1)
    assert meta["story_generation_model"] == "story-gen-model"
    assert meta["story_generation_prompt_version"] == "sg-v2"
    assert meta["host_agent_model"] == "host-model"
    assert meta["host_agent_prompt_version"] == "host-v2"
    spec = get_agent("story.prep")
    assert spec is not None and spec.kind == "hybrid"
    assert spec.flywheel_scope == "story_agent"


def test_story_prep_llm_path_fallback_and_prompt(monkeypatch) -> None:
    class StubPrepLLM:
        def __init__(self, *, fail: bool = False) -> None:
            self.fail = fail
            self.context: dict[str, Any] = {}

        def respond(self, context: dict[str, Any]) -> LLMResult:
            self.context = dict(context)
            if self.fail:
                raise RuntimeError("model unavailable")
            return LLMResult(narration="建议增加海蚀洞场景，并在开场埋下退潮时间锚。")

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=True,
            visibility="public",
        )
    )
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "story_prep_llm_enabled", True)
    with db_session() as session:
        room = session.get(Room, room_id)
        stub = StubPrepLLM()
        result = StoryPrepService(llm=stub).chat(
            room,
            gm["id"],
            [{"role": "user", "content": "增加一个海蚀洞场景"}],
        )
    assert result["source"] == "llm_story_prep"
    assert "海蚀洞" in result["reply"]
    assert result["brief"]["notes"] == ["增加一个海蚀洞场景"]
    assert stub.context["phase"] == "story_prep"
    assert stub.context["story_prep"]["brief"]["title"]

    with db_session() as session:
        room = session.get(Room, room_id)
        fallback = StoryPrepService(llm=StubPrepLLM(fail=True)).chat(
            room,
            gm["id"],
            [{"role": "user", "content": "增加一个海蚀洞场景"}],
        )
    assert fallback["source"] == "story_prep_fallback"
    assert "已记录你的修改" in fallback["reply"]
    assert "model unavailable" in fallback["llm_error"]

    prompt = build_system_prompt(
        {"phase": "story_prep", "story_prep": {"brief": result["brief"], "history": []}}
    )
    assert "故事生成 Agent 的筹备助手" in prompt
    assert "不要输出 Markdown 或 tool_calls" in prompt
    assert "tool_catalog" not in prompt


def test_story_generator_uses_generation_model(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [
                    {
                        "message": {
                            "content": '{"title":"测试","premise":"梗概","opening":"开场","beats":[]}'
                        }
                    }
                ],
                "usage": {},
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *args) -> None:
            return None

        def post(self, url, json=None, headers=None):
            captured.update(json or {})
            return _FakeResponse()

    monkeypatch.setattr(settings, "story_generation_model", "gen-only-model")
    monkeypatch.setattr(settings, "story_draft_model", "draft-fallback")
    monkeypatch.setattr(
        "app.application.story_generator_service.httpx.Client", _FakeClient
    )
    generator = StoryGeneratorService()
    generator._draft_with_llm(
        ruleset_id="custom_d100",
        tags=["ocean"],
        duration_min=30,
        adventure="灯塔",
        base={"title": "灯塔", "duration": {"target_min": 30}},
    )
    assert captured["model"] == "gen-only-model"
