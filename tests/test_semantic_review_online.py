"""运行期语义一致性审核策略：采样、落库、趋势与调优建议。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.semantic_review_platform import (
    list_records,
    record_semantic_review,
    summary,
)
from app.application.semantic_review_service import SemanticReviewService
from app.config import settings
from app.infrastructure.db.models import SemanticReviewRecord
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _SafeLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="")
        if context.get("phase") == "start":
            return LLMResult(narration="灯塔的门虚掩着。")
        return LLMResult(narration="雨声压低了，你听见远处的钟响。")


class _CountingReviewer:
    def __init__(self, result: dict) -> None:
        self.result = result
        self.calls = 0

    def review(self, narrative: str, *, facts=None, state=None) -> dict:
        self.calls += 1
        return dict(self.result)


def _room() -> tuple[int, dict]:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def _last_snapshot(service: GameService, room_id: int, profile_id: int) -> dict:
    snapshots = service.list_turn_snapshots(room_id, profile_id)
    return next(
        item["payload"]
        for item in snapshots
        if item["payload"].get("entry_kind") == "action"
    )


def test_semantic_sampling_can_skip_without_calling_reviewer(monkeypatch) -> None:
    monkeypatch.setattr(settings, "semantic_review_enabled", True)
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 0.0)
    room_id, profile = _room()
    reviewer = _CountingReviewer(
        {"status": "ok", "ok": True, "issues": [], "usage": {}}
    )
    service = GameService(llm=_SafeLLM(), semantic_reviewer=reviewer)
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我继续往里走", profile_id=profile["id"])
    assert reviewer.calls == 0
    payload = _last_snapshot(service, room_id, profile["id"])
    assert payload["narration_validation"]["semantic"]["status"] == "skipped"
    assert list_records(room_id=room_id) == []
    assert summary()["total"] == 0


def test_semantic_review_runtime_success_is_persisted_and_aggregated(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "semantic_review_enabled", True)
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 1.0)
    room_id, profile = _room()
    reviewer = _CountingReviewer(
        {
            "status": "ok",
            "ok": True,
            "issues": [],
            "usage": {"prompt_tokens": 10},
            "model": "fake-semantic-check",
            "latency_ms": 12.4,
        }
    )
    service = GameService(llm=_SafeLLM(), semantic_reviewer=reviewer)
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我继续往里走", profile_id=profile["id"])
    assert reviewer.calls >= 1
    payload = _last_snapshot(service, room_id, profile["id"])
    assert payload["narration_validation"]["semantic"]["status"] == "ok"
    records = list_records(room_id=room_id)
    assert len(records) == 1
    assert records[0]["status"] == "ok"
    assert records[0]["ok"] is True
    assert records[0]["model"] == "fake-semantic-check"
    assert records[0]["latency_ms"] == 12
    assert records[0]["blocked"] is False
    aggregated = summary(window_days=30)
    assert aggregated["total"] == 1
    assert aggregated["passed"] == 1
    assert aggregated["failed"] == 0
    assert aggregated["pass_rate"] == 1.0
    assert aggregated["by_day"]


def test_semantic_review_error_fails_open_and_records_error(monkeypatch) -> None:
    monkeypatch.setattr(settings, "semantic_review_enabled", True)
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 1.0)
    room_id, profile = _room()
    reviewer = _CountingReviewer(
        {
            "status": "error",
            "ok": True,
            "issues": [],
            "usage": {},
            "error": "timeout",
            "model": "fake-semantic-check",
            "latency_ms": 20,
        }
    )
    service = GameService(llm=_SafeLLM(), semantic_reviewer=reviewer)
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我继续往里走", profile_id=profile["id"])
    payload = _last_snapshot(service, room_id, profile["id"])
    assert payload["narration_validation"]["semantic"]["status"] == "error"
    assert payload["narration_validation"]["blocked"] is False
    records = list_records(room_id=room_id, status="error")
    assert len(records) == 1
    assert records[0]["error"] == "timeout"
    aggregated = summary()
    assert aggregated["total"] == 1
    assert aggregated["errors"] == 1
    assert aggregated["error_rate"] == 1.0
    assert aggregated["pass_rate"] == 0.0


def test_semantic_review_records_drive_quality_summary_and_tuning(client: TestClient) -> None:
    with db_session() as session:
        for index in range(5):
            record_semantic_review(
                session,
                room_id=100 + index,
                turn_id=f"turn-{index}",
                semantic={
                    "status": "ok",
                    "ok": False,
                    "issues": [
                        {
                            "code": "semantic.contradiction",
                            "severity": "error",
                            "detail": "状态矛盾",
                        }
                    ],
                    "model": "deepseek-flash",
                    "latency_ms": 30,
                },
                blocked=True,
                revision_applied=False,
            )
    response = client.get("/api/v1/quality-platform/semantic-reviews?window_days=30&limit=20")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema_version"] == "semantic_review_platform.v1"
    assert body["summary"]["total"] == 5
    assert body["summary"]["failed"] == 5
    assert body["summary"]["fail_rate"] == 1.0
    assert body["summary"]["issue_codes"] == {"semantic.contradiction": 5}
    assert len(body["items"]) == 5

    summary_payload = client.get("/api/v1/quality-platform/summary").json()
    assert summary_payload["semantic_review"]["total"] == 5

    analyzed = client.post("/api/v1/quality-platform/tuning/analyze")
    assert analyzed.status_code == 200, analyzed.text
    report = analyzed.json()
    assert report["evidence"]["semantic_review"]["failed"] == 5
    assert any(
        item["id"] == "semantic_review:contradictions"
        for item in report["proposals"]
    )


def test_semantic_review_error_rate_proposal_and_sampling_stability(
    client: TestClient, monkeypatch
) -> None:
    with db_session() as session:
        for index in range(5):
            record_semantic_review(
                session,
                room_id=200 + index,
                turn_id=f"err-{index}",
                semantic={
                    "status": "error",
                    "ok": True,
                    "issues": [],
                    "error": "timeout",
                    "model": "deepseek-flash",
                },
            )
    analyzed = client.post("/api/v1/quality-platform/tuning/analyze").json()
    assert any(
        item["id"] == "semantic_review:model_errors"
        for item in analyzed["proposals"]
    )

    monkeypatch.setattr(settings, "semantic_review_enabled", True)
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 0.5)
    first = GameService._semantic_review_selected(7, "turn-abc")
    assert first == GameService._semantic_review_selected(7, "turn-abc")
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 0.0)
    assert GameService._semantic_review_selected(7, "turn-abc") is False
    monkeypatch.setattr(settings, "semantic_review_sample_rate", 1.0)
    assert GameService._semantic_review_selected(7, "turn-abc") is True


def test_semantic_review_service_disabled_defaults_and_model_metadata() -> None:
    result = SemanticReviewService().review("你的 HP 变成 99。", facts=[], state={})
    assert result["status"] == "disabled"
    assert result["issues"] == []
    assert "model" in result and "latency_ms" in result
