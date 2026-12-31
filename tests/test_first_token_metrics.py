"""首字输出速度指标：领域统计、飞轮聚合与质量中台 API。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.application.flywheel_service import aggregate, summarize_room
from app.application.streaming_metrics_service import summarize_first_token_metrics
from app.domain.llmops import (
    first_token_timings_from_snapshots,
    summarize_first_token_timings,
)
from app.infrastructure.db.models import TurnSnapshot, utcnow
from app.infrastructure.db.session import db_session


def _timing(
    first: float,
    narrate_first: float,
    *,
    mode: str = "stream",
    plan: float = 2000.0,
    narrate: float = 1500.0,
) -> dict:
    return {
        "entry_kind": "action",
        "extra": {
            "phase_timings_ms": {
                "plan_ms": plan,
                "narrate_ms": narrate,
                "first_token_ms": first,
                "narrate_first_token_ms": narrate_first,
                "first_token_mode": mode,
                "total_ms": narrate + 3000.0,
            }
        },
    }


def test_summarize_first_token_timings_distribution_and_targets() -> None:
    timings = [
        _timing(4000.0, 1500.0, mode="stream"),
        _timing(5000.0, 2000.0, mode="stream"),
        _timing(6000.0, 2500.0, mode="stream"),
        _timing(9000.0, 3500.0, mode="buffered", plan=2500.0, narrate=6000.0),
    ]
    summary = summarize_first_token_timings(
        first_token_timings_from_snapshots(timings), target_ms=6000
    )
    assert summary["samples"] == 4
    assert summary["avg_ms"] == 6000.0
    assert summary["max_ms"] == 9000.0
    assert summary["min_ms"] == 4000.0
    assert summary["p50_ms"] == 5000.0
    assert summary["p95_ms"] == 9000.0
    assert summary["narrate_first_token_ms_avg"] == 2375.0
    assert summary["streamed_turns"] == 3
    assert summary["buffered_turns"] == 1
    assert summary["streamed_rate"] == 0.75
    assert summary["modes"] == {"buffered": 1, "stream": 3}
    assert summary["target_ms"] == 6000.0
    assert summary["within_target_turns"] == 3
    assert summary["within_target_rate"] == 0.75
    # 缺失 first_token_ms 的旧快照不伪造指标。
    legacy = {"entry_kind": "action", "extra": {"phase_timings_ms": {"narrate_ms": 2000}}}
    assert first_token_timings_from_snapshots([legacy]) == [legacy["extra"]["phase_timings_ms"]]
    empty = summarize_first_token_timings([])
    assert empty["samples"] == 0
    assert empty["avg_ms"] is None
    assert empty["streamed_rate"] is None


def test_flywheel_room_and_aggregate_carry_first_token_metrics() -> None:
    room = summarize_room(
        {
            "room_id": 1,
            "completed": True,
            "turns": 2,
            "llm_errors": 0,
            "fallbacks": 0,
            "action_latencies_ms": [4000.0, 5000.0],
        },
        snapshots=[
            _timing(4000.0, 1500.0, mode="stream"),
            _timing(6000.0, 2500.0, mode="buffered"),
            # 开局快照不计入动作回合首字样本。
            {"entry_kind": "start", "extra": {"phase_timings_ms": {"first_token_ms": 100.0}}},
        ],
        events=[],
        state={},
        run_sheet={"key_nodes": []},
    )
    assert room["first_token_samples"] == 2
    assert room["first_token_ms_avg"] == 5000.0
    assert room["first_token_ms_p95"] == 6000.0
    assert room["first_token_ms_max"] == 6000.0
    assert room["narrate_first_token_ms_avg"] == 2000.0
    assert room["first_token_streamed_turns"] == 1
    assert room["first_token_buffered_turns"] == 1
    assert room["first_token_streamed_rate"] == 0.5
    assert room["first_token_modes"] == {"buffered": 1, "stream": 1}
    summary = aggregate([room])
    assert summary["first_token_samples"] == 2
    assert summary["first_token_ms_avg"] == 5000.0
    assert summary["first_token_ms_max"] == 6000.0
    assert summary["first_token_streamed_rate"] == 0.5
    assert summary["first_token_target_ms"] == 6000
    assert summary["first_token_within_target_rate"] == 1.0


def test_first_token_quality_platform_api(client: TestClient) -> None:
    with db_session() as session:
        session.add(
            TurnSnapshot(
                room_id=7,
                turn_id="turn-ft-1",
                mode="ai_gm",
                ruleset_mode="coc",
                node_id="n1",
                intent_label="investigate",
                payload_json=_timing(4200.0, 1600.0, mode="stream"),
                created_at=utcnow(),
            )
        )
        session.add(
            TurnSnapshot(
                room_id=7,
                turn_id="turn-ft-2",
                mode="ai_gm",
                ruleset_mode="coc",
                node_id="n2",
                intent_label="investigate",
                payload_json=_timing(8100.0, 3200.0, mode="stream_fallback"),
                created_at=utcnow(),
            )
        )
    payload = summarize_first_token_metrics(room_id=7, window_days=30)
    assert payload["schema_version"] == "first_token_metrics.v1"
    assert payload["summary"]["samples"] == 2
    assert payload["summary"]["avg_ms"] == 6150.0
    assert payload["summary"]["p95_ms"] == 8100.0
    assert payload["summary"]["streamed_rate"] == 0.5
    assert payload["summary"]["within_target_turns"] == 1
    assert len(payload["recent"]) == 2
    assert payload["recent"][0]["turn_id"] == "turn-ft-2"
    assert payload["by_day"]

    response = client.get(
        "/api/v1/quality-platform/first-token",
        params={"room_id": 7, "window_days": 30, "limit": 50},
    )
    assert response.status_code == 200
    assert response.json()["summary"]["samples"] == 2
    summary_response = client.get("/api/v1/quality-platform/summary")
    assert summary_response.status_code == 200
    assert "first_token" in summary_response.json()
