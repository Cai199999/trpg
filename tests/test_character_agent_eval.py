from app.application.character_agent_eval import (
    check_name,
    compare_stability,
    sample_cases,
)
from app.application.character_agent_service import CharacterAgentService
from app.application.flywheel_service import report_markdown

BASE = {
    "summary": {
        "model_rate": 1.0,
        "signature_2_3_rate": 1.0,
        "name_valid_rate": 1.0,
        "occupation_match_rate": 1.0,
        "avg_latency_ms": 3000,
        "estimated_cost_usd": 0.003,
        "failures": 0,
    }
}


def test_no_regression() -> None:
    result = compare_stability(
        {
            "model_rate": 1.0,
            "signature_2_3_rate": 1.0,
            "name_valid_rate": 1.0,
            "occupation_match_rate": 1.0,
            "avg_latency_ms": 3100,
            "estimated_cost_usd": 0.0032,
            "failures": 0,
        },
        BASE,
    )
    assert result["regression"] is False
    assert result["reasons"] == []


def test_rate_and_failure_regression() -> None:
    result = compare_stability(
        {
            "model_rate": 0.7,
            "signature_2_3_rate": 0.6,
            "name_valid_rate": 0.8,
            "occupation_match_rate": 0.7,
            "avg_latency_ms": 5000,
            "estimated_cost_usd": 0.01,
            "failures": 3,
        },
        BASE,
    )
    assert result["regression"] is True
    assert len(result["reasons"]) >= 5


def _sample_result() -> dict:
    return {
        "reply": "ok",
        "sheet": {
            "name": "艾琳·布莱克",
            "occupation": "考古学家",
            "gender": "女",
        },
        "source": "model",
        "server_skills": ["library_use", "spot_hidden"],
        "fallback_fields": [],
        "latency_ms": 1200,
        "total_tokens": 900,
        "cost_usd": 0.001,
    }


def test_sample_cases_runs_multiturn_and_summarizes() -> None:
    cases = [
        {
            "id": "archaeologist_multiturn",
            "messages": [
                {"role": "user", "content": "我想成为考古学家"},
                {"role": "user", "content": "更偏遗迹和文献"},
            ],
            "occupation_contains": "考古",
        }
    ]
    histories: list[list[str]] = []

    def ask(case: dict, history: list[dict[str, str]]) -> dict:
        histories.append([message["content"] for message in history])
        return _sample_result()

    sampled = sample_cases(cases, 1, ask)

    # 第二轮历史应包含第一轮 assistant 回复。
    assert histories == [
        ["我想成为考古学家"],
        ["我想成为考古学家", "ok", "更偏遗迹和文献"],
    ]
    assert sampled["summary"]["total"] == 1
    assert sampled["summary"]["model_rate"] == 1.0
    assert sampled["summary"]["signature_2_3_rate"] == 1.0
    assert sampled["summary"]["name_valid_rate"] == 1.0
    assert sampled["summary"]["occupation_match_rate"] == 1.0
    assert sampled["summary"]["failures"] == 0


def test_sample_cases_records_chat_failure() -> None:
    def ask(case: dict, history: list[dict[str, str]]) -> dict:
        raise RuntimeError("quota exhausted")

    sampled = sample_cases(
        [{"id": "doctor", "message": "我想成为医生", "min_skills": 2}], 1, ask
    )

    assert sampled["rows"] == []
    assert sampled["summary"]["total"] == 0
    assert sampled["failures"][0]["reason"] == "chat: quota exhausted"


def test_explicit_photographer_occupation_overrides_default() -> None:
    service = CharacterAgentService()

    sheet = service._fill_basic_fields(
        {"name": "艾琳·布莱克", "occupation": "调查员"},
        "coc",
        [{"role": "user", "content": "我想成为一名摄影师，习惯用镜头记录现场"}],
    )

    assert sheet["occupation"] == "摄影师"


def test_check_name_rejects_placeholders() -> None:
    assert check_name("艾琳·布莱克") is True
    assert check_name("Elias Crane") is False
    assert check_name("待定") is False


def test_flywheel_markdown_includes_character_agent() -> None:
    report = {
        "scenarios": ["coc"],
        "provider": "openai_compatible",
        "model": "deepseek-v4-pro",
        "effort": "low",
        "leaks": 0,
        "summary": {
            "rooms": 1,
            "replay_samples": 1,
            "completion_rate": 1.0,
            "ending_rate": 1.0,
            "anchor_hit_rate": 1.0,
            "required_fact_recall_avg": 0.857,
            "contradictions": 0,
            "validation_blocked": 0,
            "guide_stuck_turns": 0,
            "replan_turns": 0,
            "tool_failures": 0,
            "unlinked_effects": 0,
            "replay_consistent": True,
        },
        "character_agent": {
            "summary": {
                "total": 1,
                "model_rate": 1.0,
                "signature_2_3_rate": 1.0,
                "name_valid_rate": 1.0,
                "occupation_match_rate": 1.0,
                "avg_latency_ms": 1200,
                "total_tokens": 900,
                "failures": 0,
            },
            "failures": [],
        },
    }

    text = report_markdown(report)

    assert "## 角色 Agent 稳定性" in text
    assert "| model 占比 | 100% |" in text
    assert "| 失败数 | 0 |" in text
