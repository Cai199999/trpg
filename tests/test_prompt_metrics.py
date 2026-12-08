import importlib.util
import json
from pathlib import Path

from app.application.prompt_metrics import context_sections, merge_prompt_sections
from app.application.keeper_policy import keeper_contract
from app.config import settings
from app.domain.token_budget import estimate_tokens
from app.infrastructure.llm.openai_compat import (
    _phase_instruction,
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


def _intent_catalog_context(confidence: float) -> dict:
    return {
        "player_intent": {"label": "combat", "confidence": confidence},
        "ruleset": {
            "tool_catalog": [
                {
                    "name": "coc_attack",
                    "description": "攻击检定；命中后掷伤害并加伤害加值。",
                    "brief": "攻击检定；命中后掷伤害。",
                    "parameters": {"properties": {"skill": {"type": "string"}}},
                },
                {
                    "name": "npc_talk",
                    "description": "与 NPC 深入交涉并返回信任范围内的信息。",
                    "brief": "与 NPC 交涉并返回可透露信息。",
                    "parameters": {"properties": {"npc_id": {"type": "string"}}},
                },
                {
                    "name": "roll_dice",
                    "description": "掷骰。",
                    "brief": "掷骰。",
                    "parameters": {"properties": {"expr": {"type": "string"}}},
                },
            ]
        },
    }


def test_compact_catalog_keeps_intent_tools_and_hides_irrelevant_briefs() -> None:
    text = _render_tool_catalog(_intent_catalog_context(0.8))
    # 战斗意图：攻击与通用掷骰保留描述。
    assert "coc_attack(skill?:str)：攻击检定；命中后掷伤害。" in text
    assert "roll_dice(expr?:str)：掷骰。" in text
    # NPC 交涉不在战斗意图内：只留签名，不展开描述。
    assert "npc_talk(npc_id?:str)" in text
    assert "与 NPC 交涉并返回可透露信息" not in text
    assert "未展开描述的工具仍可调用" in text


def test_compact_catalog_ignores_low_confidence_intent() -> None:
    text = _render_tool_catalog(_intent_catalog_context(0.3))
    assert "npc_talk(npc_id?:str)：与 NPC 交涉并返回可透露信息。" in text
    assert "未展开描述的工具仍可调用" not in text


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


def test_user_context_drops_intent_and_duplicate_module_tags() -> None:
    user_context = _user_context(
        {
            "phase": "plan",
            "player_intent": {"label": "combat", "confidence": 0.8},
            "module": {
                "id": "the_thirteenth_bell",
                "story_tags": ["钟楼", "海雾"],
                "story_source": "preset",
            },
        }
    )
    assert "player_intent" not in user_context
    assert user_context["module"] == {"id": "the_thirteenth_bell"}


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


def test_plan_instruction_requests_intent_hint_with_unclassified() -> None:
    instruction = _phase_instruction({"phase": "plan"})

    assert "intent_hint" in instruction
    assert "unclassified" in instruction
    assert "不限制可用工具" in instruction


def test_narrate_instruction_includes_clock_constraint() -> None:
    instruction = _phase_instruction({"phase": "narrate", "state": {"clock_min": 5}})

    assert "5 分钟" in instruction
    assert "时间跳跃" in instruction
