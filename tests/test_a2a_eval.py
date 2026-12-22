import json

from app.application.a2a_eval_service import A2ACase, A2AEvalService, load_cases
from app.application.item_agent_service import item_agent_executor


def _cases() -> list[A2ACase]:
    return [
        A2ACase(
            id="normal",
            task="story.item.create",
            from_agent="story",
            to_agent="item",
            tags=("normal",),
            expected={
                "status": "ok",
                "validator_ok": True,
                "output_contains": {"item_type": "session_item"},
            },
        ),
        A2ACase(
            id="out_of_scene",
            task="story.item.create",
            from_agent="story",
            to_agent="item",
            tags=("boundary",),
            expected={"status": "rejected", "error_code": "OUT_OF_SCENE"},
        ),
    ]


def _good(case: A2ACase) -> dict:
    if case.id == "normal":
        return {
            "status": "ok",
            "output": {"item_type": "session_item"},
            "validator": {"ok": True},
        }
    return {
        "status": "rejected",
        "error_code": "OUT_OF_SCENE",
        "validator": {"ok": False},
    }


def _bad(case: A2ACase) -> dict:
    return {
        "status": "failed",
        "error_code": "Boom",
        "validator": {"ok": False},
    }


def _raises(case: A2ACase) -> dict:
    raise RuntimeError("executor down")


def test_run_reports_pass_rate_and_failures() -> None:
    report = A2AEvalService().run(_cases(), _good)
    assert report["total"] == 2
    assert report["passed"] == 2
    assert report["pass_rate"] == 1.0
    assert report["by_task"]["story.item.create"]["pass_rate"] == 1.0
    assert report["by_tag"]["normal"]["passed"] == 1
    assert report["failures"] == []

    failed = A2AEvalService().run(_cases(), _bad)
    assert failed["passed"] == 0
    assert failed["failed"] == 2
    assert len(failed["failures"]) == 2
    assert any("status" in issue for issue in failed["failures"][0]["issues"])


def test_executor_exception_is_failed() -> None:
    report = A2AEvalService().run(_cases()[:1], _raises)
    assert report["passed"] == 0
    assert report["results"][0]["status"] == "failed"
    assert report["results"][0]["error_code"] == "RuntimeError"


def test_compare_detects_regression() -> None:
    result = A2AEvalService().compare(
        _cases(),
        _good,
        _bad,
        min_pass_rate=0.9,
        max_pass_rate_drop=0.05,
    )
    assert result["baseline"]["pass_rate"] == 1.0
    assert result["candidate"]["pass_rate"] == 0.0
    assert result["delta"] == -1.0
    assert result["regression"] is True
    assert result["reasons"]


def test_compare_without_regression() -> None:
    result = A2AEvalService().compare(_cases(), _good, _good)
    assert result["regression"] is False
    assert result["delta"] == 0.0


def test_item_agent_passes_golden_set() -> None:
    cases = load_cases("data/a2a/golden/cases.json")
    report = A2AEvalService().run(cases, item_agent_executor)
    assert report["pass_rate"] == 1.0, report["failures"]
    assert report["by_task"]["story.item.create"]["passed"] == len(cases)


def test_load_cases_supports_json_and_jsonl(tmp_path) -> None:
    rows = [
        {
            "id": "a",
            "task": "t",
            "from_agent": "x",
            "to_agent": "y",
            "input": {"k": "v"},
            "expected": {"status": "ok"},
            "tags": ["normal"],
        }
    ]
    json_path = tmp_path / "cases.json"
    json_path.write_text(json.dumps({"cases": rows}), encoding="utf-8")
    loaded = load_cases(json_path)
    assert loaded[0].id == "a"
    assert loaded[0].input == {"k": "v"}
    assert loaded[0].tags == ("normal",)

    jsonl_path = tmp_path / "cases.jsonl"
    jsonl_path.write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
    assert load_cases(jsonl_path)[0].id == "a"


def test_item_agent_normalizes_key_item_visibility_and_marks_source(monkeypatch) -> None:
    from app.application.item_agent_service import ItemAgentService
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")

    def fake_llm(self, payload, *, item_type, seed):
        return (
            {
                "name": "灯室校时钥",
                "description": "一枚磨亮的黄铜钥片。",
                "item_type": "key_item",
                "uses_remaining": None,
                "effects": [],
                "visibility": "personal",
                "node_id": "kn_03",
                "clue_id": None,
            },
            {"total_tokens": 12},
        )

    monkeypatch.setattr(ItemAgentService, "_generate_with_llm", fake_llm)
    result = ItemAgentService().create(
        {"scene": "灯塔控制台", "item_type": "key_item", "node_id": "kn_03"},
        seed=7,
    )
    assert result["status"] == "ok"
    assert result["output"]["visibility"] == "public"
    assert result["meta"] == {"used_fallback": False, "source": "llm"}


def test_item_agent_records_fallback_reason(monkeypatch) -> None:
    from app.application.item_agent_service import ItemAgentService
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")

    def broken_llm(self, payload, *, item_type, seed):
        raise RuntimeError("upstream 502")

    monkeypatch.setattr(ItemAgentService, "_generate_with_llm", broken_llm)
    result = ItemAgentService().create(
        {"scene": "钟楼", "item_type": "session_item", "uses": 2}, seed=7
    )
    assert result["status"] == "ok"
    assert result["meta"]["used_fallback"] is True
    assert result["meta"]["source"] == "deterministic_template"
    assert "upstream 502" in result["meta"]["fallback_reason"]
