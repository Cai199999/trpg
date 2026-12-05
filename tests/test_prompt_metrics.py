import importlib.util
import json
from pathlib import Path

from app.application.prompt_metrics import context_sections, merge_prompt_sections
from app.application.keeper_policy import keeper_contract
from app.config import settings
from app.domain.token_budget import estimate_tokens
from app.infrastructure.llm.openai_compat import (
    _phase_max_tokens,
    _render_tool_catalog,
    _user_context,
    build_system_prompt_with_sections,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prompt_budget.py"
spec = importlib.util.spec_from_file_location("prompt_budget", SCRIPT)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)


def test_estimate_tokens_is_cheap_and_stable() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") == 4
    assert estimate_tokens("hello world") == 3


def test_context_sections_breakdown_keeps_top_level_keys() -> None:
    sections = context_sections(
        {
            "messages": [{"role": "user", "text": "你好"}],
            "world": {"title": "钟楼"},
            "irrelevant_meta": "abc",
        }
    )
    assert sections["messages"] >= 1
    assert sections["world"] >= 1
    assert sections["other"] >= 1


def test_merge_prompt_sections_sums_numeric_values() -> None:
    merged = merge_prompt_sections(
        {"base": 10, "messages": 5},
        {"base": 3, "messages": 2},
    )
    assert merged["base"] == 13
    assert merged["messages"] == 7


def test_system_prompt_sections_include_keeper_tools_and_phase() -> None:
    _, sections = build_system_prompt_with_sections(
        {
            "phase": "narrate",
            "keeper": keeper_contract("coc7e"),
            "ruleset": {
                "system_prompt": "规则片段",
                "agent_background": "CoC 背景",
                "tool_catalog": [
                    {
                        "name": "npc_talk",
                        "description": "NPC 交涉",
                        "parameters": {"type": "object"},
                    }
                ],
            },
        }
    )
    assert sections["base"] > 0
    assert sections["ruleset"] > 0
    assert sections["background"] > 0
    assert sections["keeper"] > 0
    assert sections["tools"] > 0
    assert sections["phase"] > 0


def test_compact_tool_catalog_uses_signatures() -> None:
    parameters = {
        "type": "object",
        "properties": {
            "kind": {"enum": ["skill", "characteristic"]},
            "skill": {"type": "string"},
            "difficulty": {"enum": ["regular", "hard", "extreme"]},
            "bonus_dice": {"type": "integer"},
        },
        "required": ["kind", "skill"],
    }
    text = _render_tool_catalog(
        {
            "ruleset": {
                "tool_catalog": [
                    {
                        "name": "coc_check",
                        "description": "CoC 检定",
                        "parameters": parameters,
                    }
                ]
            }
        }
    )
    assert (
        "- coc_check(kind:skill|characteristic, skill:str, "
        "difficulty?:regular|hard|extreme, bonus_dice?:int)：CoC 检定"
    ) in text
    assert "参数 schema:" not in text
    assert estimate_tokens(text) < estimate_tokens(
        "- coc_check: CoC 检定 参数 schema: "
        + json.dumps(parameters, ensure_ascii=False)
    )


def test_user_context_strips_prompt_duplicates() -> None:
    user_context = _user_context(
        {
            "phase": "plan",
            "keeper": {"id": "coc_keeper_v1", "principles": ["x"]},
            "ruleset": {
                "id": "coc7e",
                "system_prompt": "规则片段",
                "agent_background": "CoC 背景",
                "tool_catalog": [{"name": "npc_talk"}],
                "license": {"name": "CC BY"},
            },
            "world": {"title": "钟楼"},
        }
    )
    assert "keeper" not in user_context
    assert "system_prompt" not in user_context["ruleset"]
    assert "agent_background" not in user_context["ruleset"]
    assert "tool_catalog" not in user_context["ruleset"]
    assert "license" not in user_context["ruleset"]
    assert user_context["ruleset"]["id"] == "coc7e"
    assert user_context["world"]["title"] == "钟楼"


def test_user_context_drops_diagnostics_and_repeated_story_fields() -> None:
    """诊断字段、Mock 专用字段与后置回合重复内容不进入真实模型输入。"""
    user_context = _user_context(
        {
            "phase": "plan",
            "context_meta": {"included_messages": 8, "ruleset_id": "coc7e"},
            "run_sheet": {"id": "mod", "opening": "开场白"},
            "world": {"title": "钟楼", "opening": "开场白", "premise": "梗概"},
            "story_bible": {"premise": "梗概", "remaining_beats": ["敲钟"]},
        }
    )
    assert "context_meta" not in user_context
    assert "run_sheet" not in user_context
    assert "opening" not in user_context["world"]
    assert "premise" not in user_context["world"]
    assert user_context["story_bible"]["premise"] == "梗概"


def test_user_context_keeps_opening_on_start() -> None:
    """开局还没有 messages，opening 必须保留；同时去重 run_sheet。"""
    user_context = _user_context(
        {
            "phase": "start",
            "context_meta": {"included_messages": 0},
            "run_sheet": {"id": "mod", "opening": "开场白"},
            "world": {"title": "钟楼", "opening": "开场白", "premise": "梗概"},
            "story_bible": {"premise": "梗概"},
        }
    )
    assert user_context["world"]["opening"] == "开场白"
    assert "premise" not in user_context["world"]
    assert "run_sheet" not in user_context
    assert "context_meta" not in user_context


def test_phase_token_budgets_follow_config() -> None:
    assert _phase_max_tokens("plan") == settings.llm_plan_max_tokens
    assert _phase_max_tokens("narrate") == settings.llm_narrate_max_tokens
    assert _phase_max_tokens("start") == settings.llm_start_max_tokens
    assert _phase_max_tokens(None) >= settings.llm_plan_max_tokens


def test_summarize_snapshots_aggregates_prompt_sections() -> None:
    payloads = [
        {
            "extra": {
                "usage": {"prompt_tokens": 1000},
                "prompt_sections": {
                    "plan": {
                        "system": {"base": 10, "tools": 20},
                        "context": {"messages": 30},
                        "estimated_total": 60,
                    },
                    "narrate": {
                        "system": {"base": 10},
                        "context": {"messages": 50},
                        "estimated_total": 60,
                    },
                },
            }
        }
    ]
    summary = module.summarize_snapshots(payloads)
    assert summary["samples"] == 1
    assert summary["actual_prompt_tokens_avg"] == 1000
    assert summary["phases"]["plan"]["calls"] == 1
    assert summary["phases"]["plan"]["avg_estimated_total"] == 60
    assert summary["phases"]["plan"]["avg_sections"]["system.base"] == 10
    assert summary["phases"]["narrate"]["avg_sections"]["context.messages"] == 50
