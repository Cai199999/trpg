from app.application.character_agent_eval import compare_stability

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
