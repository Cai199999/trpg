import json

from app.application.intent_cluster_service import (
    extract_unclassified_actions,
    parse_candidates,
    propose_categories,
)
from app.config import settings


def test_extract_unclassified_actions_normalizes_and_counts() -> None:
    payloads = [
        {"intent_label": "unclassified", "player_input": "我割断钟绳"},
        {"intent_label": "other", "player_input": "我割断钟绳"},
        {"intent_label": "investigate", "player_input": "我调查四周"},
        {"intent_label": "unclassified", "player_input": "   "},
    ]

    actions = extract_unclassified_actions(payloads)

    assert actions == [{"text": "我割断钟绳", "count": 2}]


def test_parse_candidates_validates_and_caps() -> None:
    candidates = [
        {
            "id": f"cat-{index}",
            "name": f"类别{index}",
            "description": "说明",
            "examples": ["例"],
        }
        for index in range(4)
    ]
    text = json.dumps({"candidates": candidates}, ensure_ascii=False)

    parsed = parse_candidates(text)

    assert len(parsed) == 3
    assert parsed[0]["id"] == "cat-0"


def test_parse_candidates_drops_invalid_entries() -> None:
    assert parse_candidates("没有 JSON") == []
    assert parse_candidates('{"candidates": [{"id": "only-id"}]}') == []


def test_propose_categories_falls_back_without_real_model(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_provider", "mock")

    result = propose_categories([{"text": "我割断钟绳", "count": 3}])

    assert result["status"] == "fallback"
    assert result["candidates"] == []
