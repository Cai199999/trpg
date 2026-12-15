"""智能体登记表与小型 Agent prompt 预算回归。"""

from fastapi.testclient import TestClient

from app.application.agent_registry import (
    AGENT_REGISTRY,
    get_agent,
    markdown_table,
    registry_payload,
    validate_registry,
)
from app.application.character_agent_service import CharacterAgentService
from app.application.character_service import CharacterService
from app.application.profile_service import ProfileService
from app.application.secret_thread_service import SecretThreadService
from app.config import settings


def test_registry_contains_all_known_agents_and_validates() -> None:
    ids = {spec.id for spec in AGENT_REGISTRY}
    assert {
        "gm.coc",
        "gm.dnd",
        "gm.custom",
        "character",
        "story.generator",
        "story.prep",
        "gm.assist",
        "secret.thread",
        "action.options",
        "item.agent",
        "ai.director",
        "diagnosis",
        "avatar.generator",
        "ai.player",
    } <= ids
    # 每个 ID 唯一，服务路径可导入，模型/预算配置项真实存在。
    assert validate_registry() == []
    assert get_agent("gm.coc") is not None
    assert get_agent("not-exist") is None


def test_registry_payload_exposes_model_and_budget() -> None:
    payload = registry_payload()
    by_id = {item["id"]: item for item in payload["items"]}
    assert payload["count"] == len(AGENT_REGISTRY)
    assert by_id["character"]["model"] == (
        settings.character_agent_model or settings.deepseek_model
    )
    assert by_id["character"]["max_tokens"]["llm_character_max_tokens"] == (
        settings.llm_character_max_tokens
    )
    assert by_id["story.generator"]["max_tokens"]["llm_story_draft_max_tokens"] == (
        settings.llm_story_draft_max_tokens
    )
    assert by_id["secret.thread"]["max_tokens"]["llm_secret_max_tokens"] == (
        settings.llm_secret_max_tokens
    )
    assert by_id["ai.player"]["status"] == "active"
    assert by_id["action.options"]["model"] == (
        settings.action_option_model or settings.deepseek_model
    )
    assert by_id["action.options"]["max_tokens"]["action_option_max_tokens"] == (
        settings.action_option_max_tokens
    )
    assert by_id["item.agent"]["model"] == (
        settings.item_agent_model or settings.deepseek_model
    )
    assert by_id["item.agent"]["max_tokens"]["item_agent_max_tokens"] == (
        settings.item_agent_max_tokens
    )
    assert "gm.coc" in markdown_table()


def test_agents_api_returns_registry(client: TestClient) -> None:
    body = client.get("/api/v1/agents").json()
    assert body["count"] == len(AGENT_REGISTRY)
    assert body["validation_issues"] == []
    assert any(item["id"] == "gm.coc" for item in body["items"])


def test_character_prompt_is_compact_and_partial_sheet_merges() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    form = CharacterService().get_form(profile["id"])
    default_sheet = form.get("base_sheet") or form["default_sheet"]
    service = CharacterAgentService()
    system = service._build_system_prompt("coc", default_sheet, form)
    # 不再整表上送 47 项技能或完整表单 schema。
    assert "sections" not in system
    assert len(system) < 3000
    assert "标准技能" in system
    # 模型只回增量字段时，默认卡不能被清空。
    merged = service._merge_sheet(
        default_sheet,
        {"name": "林默", "characteristics": {"int": 70}},
    )
    assert merged["name"] == "林默"
    assert merged["characteristics"]["int"] == 70
    assert merged["characteristics"]["edu"] == default_sheet["characteristics"]["edu"]
    assert len(merged["skills"]) == len(default_sheet["skills"])


def test_secret_private_history_is_trimmed() -> None:
    class FakeRepo:
        def list_events(self, session, room_id):
            return [
                {
                    "type": "gm.message" if index % 2 else "gm.reply",
                    "payload": {
                        "thread_id": "thread_1",
                        "text": "很长的私聊历史。" * 30,
                    },
                }
                for index in range(12)
            ]

    service = SecretThreadService(repo=FakeRepo())
    thread = type("Thread", (), {"public_id": "thread_1"})()
    history = service._private_history(None, type("Room", (), {"id": 1})(), thread)
    assert len(history) == settings.llm_secret_history_messages
    assert all(
        len(message["content"]) <= settings.llm_secret_history_chars
        for message in history
    )


def test_small_agent_output_budgets_are_tight() -> None:
    # 故事 draft 只输出四个短字段；非推理模型 512 足够，v4 推理需要给思维链留预算。
    budget_cap = 2048 if settings.llm_reasoning_effort else 512
    assert settings.llm_story_draft_max_tokens <= budget_cap
    assert settings.llm_character_history_messages <= 6
    assert settings.llm_secret_history_messages <= 6
