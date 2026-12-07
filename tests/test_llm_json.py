import pytest

from app.infrastructure.llm.openai_compat import _extract_json


def test_extract_json_ignores_trailing_explanation() -> None:
    text = '{"reply": "ok", "sheet": {"name": "A"}}\n下面是解释：不要当真。'
    assert _extract_json(text)["sheet"]["name"] == "A"


def test_extract_json_ignores_second_object() -> None:
    text = '{"reply": "ok"}{"extra": true}'
    assert _extract_json(text)["reply"] == "ok"


def test_extract_json_supports_markdown_fence() -> None:
    text = '```json\n{"reply": "ok"}\n```'
    assert _extract_json(text)["reply"] == "ok"


def test_extract_json_rejects_no_object() -> None:
    with pytest.raises(ValueError):
        _extract_json("没有 JSON")
