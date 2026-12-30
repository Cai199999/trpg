"""飞轮基线校准与刷新入口：分布统计、新鲜度/样本门禁与 dry-run 计划。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.application.flywheel_calibration_service import calibrate_baselines


def _write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _story_baseline(
    *,
    generated_at: datetime,
    samples: int = 2,
    mock: bool = False,
    hard_pass: bool = True,
    details: list[dict] | None = None,
) -> dict:
    return {
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "tier": "story_30",
        "provider": "mock" if mock else "openai_compatible",
        "model": "deepseek-flash",
        "mock": mock,
        "rooms_completed": samples,
        "summary": {
            "completion_rate": 1.0,
            "required_fact_recall_avg": 0.75,
            "anchor_hit_rate": 1.0,
            "contradictions": 2,
            "tool_failures": 0,
            "clue_source_visibility_avg": 1.0,
            "story_depth_profile_complete_rate": 1.0,
            "foreshadowing_overdue": 1,
        },
        "hard_flywheel": {"passed": hard_pass, "reasons": [] if hard_pass else ["x"]},
        "details": details or [],
    }


def test_calibration_computes_distribution_suggestions_and_health(tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, tzinfo=timezone.utc)
    details = [
        {
            "metrics": {
                "completed": True,
                "required_fact_recall_avg": 0.5,
                "anchor_hit_rate": 1.0,
                "contradictions": 0,
                "tool_failures": 0,
                "clue_source_visibility_avg": 1.0,
                "story_depth_profile_complete_rate": 1.0,
                "foreshadowing_overdue": 1,
            }
        },
        {
            "metrics": {
                "completed": True,
                "required_fact_recall_avg": 1.0,
                "anchor_hit_rate": 1.0,
                "contradictions": 2,
                "tool_failures": 0,
                "clue_source_visibility_avg": 1.0,
                "story_depth_profile_complete_rate": 1.0,
                "foreshadowing_overdue": 1,
            }
        },
    ]
    fresh = _write(
        tmp_path / "v4_story_30.json",
        _story_baseline(generated_at=now - timedelta(days=2), samples=2, details=details),
    )
    stale = _write(
        tmp_path / "v4_story_45.json",
        _story_baseline(
            generated_at=now - timedelta(days=90),
            samples=4,
            mock=True,
            hard_pass=False,
        ),
    )
    report = calibrate_baselines(
        baseline_dir=tmp_path, files=[fresh, stale], now=now
    )
    assert report["schema_version"] == "flywheel_calibration.v1"
    by_name = {row["name"]: row for row in report["baselines"]}
    story = by_name["v4_story_30"]
    assert story["freshness"] == "fresh"
    assert story["sample_status"] == "below_min"
    assert any("below_min_samples" in item for item in story["issues"])
    recall = story["thresholds"]["max_recall_drop"]
    assert recall["metric"] == "required_fact_recall_avg"
    assert recall["sample_count"] == 2
    assert recall["sample_source"] == "details"
    assert recall["std"] > 0
    assert recall["review_recommended"] is True
    assert recall["suggested_threshold"] > recall["current_threshold"]
    # completion_rate 从 completed 字段派生，两房间一致 std=0，不误报调整。
    completion = story["thresholds"]["max_completion_drop"]
    assert completion["sample_count"] == 2
    assert completion["review_recommended"] is False
    contradiction = story["thresholds"]["max_contradiction_increase"]
    assert contradiction["direction"] == "increase"
    assert contradiction["suggested_threshold"] >= 2
    assert contradiction["review_recommended"] is True

    old = by_name["v4_story_45"]
    assert old["freshness"] == "stale"
    assert old["mock"] is True
    assert old["hard_pass"] is False
    assert old["sample_status"] == "ok"
    summary = report["summary"]
    assert summary["total"] == 2
    assert summary["fresh"] == 1
    assert summary["stale"] == 1
    assert summary["below_min_samples"] == 1
    assert summary["mock"] == 1
    assert summary["hard_gate_failed"] == 1
    assert summary["threshold_review_count"] >= 2
    assert any(
        item["baseline"] == "v4_story_30"
        and item["threshold_key"] == "max_recall_drop"
        for item in report["threshold_reviews"]
    )


def test_calibration_api_and_quality_summary(client: TestClient) -> None:
    response = client.get("/api/v1/quality-platform/baselines/calibration")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["schema_version"] == "flywheel_calibration.v1"
    assert payload["summary"]["total"] >= 8
    names = {row["name"] for row in payload["baselines"]}
    assert {"v4_story_30", "v4_story_45", "v4_story_60", "v4_story_long",
            "agent_story", "agent_host", "agent_kp", "agent_ai_player"} <= names
    assert payload["settings"]["min_samples"] >= 1
    assert payload["settings"]["max_age_days"] >= 1
    summary_payload = client.get("/api/v1/quality-platform/summary").json()
    assert "baseline_calibration" in summary_payload
    assert summary_payload["baseline_calibration"]["total"] >= 8


def test_refresh_plan_dry_run_and_min_sample_enforcement(tmp_path: Path) -> None:
    from scripts.refresh_flywheel_baselines import build_refresh_plan, parse_args

    args = parse_args(
        ["--target", "story_30", "--dry-run", "--out-dir", str(tmp_path)]
    )
    plan, errors = build_refresh_plan(args, min_samples=4)
    assert errors == []
    assert plan["steps"][0]["target"] == "story_30"
    assert plan["steps"][0]["rooms"] == 4
    assert "story_tier_baseline.py" in " ".join(plan["steps"][0]["command"])
    assert plan["steps"][0]["outputs"] == [str(tmp_path / "v4_story_30.json")]

    args_all = parse_args(
        [
            "--target",
            "all",
            "--rooms",
            "2",
            "--out-dir",
            str(tmp_path),
        ]
    )
    _, errors = build_refresh_plan(args_all, min_samples=4)
    assert any("低于最小样本" in item for item in errors)

    args_allow = parse_args(
        [
            "--target",
            "all",
            "--rooms",
            "2",
            "--allow-below-min-samples",
            "--out-dir",
            str(tmp_path),
        ]
    )
    plan_allow, errors = build_refresh_plan(args_allow, min_samples=4)
    assert errors == []
    targets = [step["target"] for step in plan_allow["steps"]]
    assert "story_30" in targets
    assert "agent_story+agent_host" in targets
    assert "agent_kp" in targets
    assert "agent_ai_player" in targets
    ai_step = next(step for step in plan_allow["steps"] if step["target"] == "agent_ai_player")
    assert ai_step["rooms"] == 2


def test_calibration_and_refresh_cli_dry_run(tmp_path: Path) -> None:
    from scripts import calibrate_flywheel_baselines, refresh_flywheel_baselines

    now = datetime.now(timezone.utc)
    _write(
        tmp_path / "v4_story_30.json",
        _story_baseline(generated_at=now, samples=2),
    )
    out = tmp_path / "calibration.json"
    code = calibrate_flywheel_baselines.main(
        ["--baseline-dir", str(tmp_path), "--json-out", str(out), "--strict"]
    )
    assert code == 1
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["summary"]["below_min_samples"] == 1
    code_non_strict = calibrate_flywheel_baselines.main(
        ["--baseline-dir", str(tmp_path), "--json-out", str(out)]
    )
    assert code_non_strict == 0

    plan_out = tmp_path / "plan.json"
    code = refresh_flywheel_baselines.main(
        [
            "--target",
            "agent_ai_player",
            "--rooms",
            "1",
            "--allow-below-min-samples",
            "--dry-run",
            "--out-dir",
            str(tmp_path),
            "--json-out",
            str(plan_out),
        ]
    )
    assert code == 0
    plan_report = json.loads(plan_out.read_text(encoding="utf-8"))
    assert plan_report["dry_run"] is True
    assert plan_report["plan"]["steps"][0]["target"] == "agent_ai_player"
    code_bad = refresh_flywheel_baselines.main(
        [
            "--target",
            "agent_ai_player",
            "--rooms",
            "1",
            "--dry-run",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert code_bad == 2


def test_refresh_run_orchestrates_and_reports_calibration(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from app.config import settings
    from scripts import refresh_flywheel_baselines as refresh

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    calls: list[list[str]] = []

    def fake_run(command, *, cwd=None, text=True):
        calls.append(list(command))
        out_index = command.index("--out") + 1
        _write(
            Path(command[out_index]),
            _story_baseline(generated_at=datetime.now(timezone.utc), samples=1),
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(refresh.subprocess, "run", fake_run)
    report_path = tmp_path / "refresh_report.json"
    code = refresh.main(
        [
            "--target",
            "story_30",
            "--rooms",
            "1",
            "--allow-below-min-samples",
            "--out-dir",
            str(tmp_path),
            "--json-out",
            str(report_path),
        ]
    )
    assert code == 0
    assert len(calls) == 1
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert payload["results"][0]["returncode"] == 0
    assert payload["calibration_summary"]["total"] == 1
    assert payload["calibration_summary"]["loaded"] == 1
    assert payload["calibration_summary"]["below_min_samples"] == 1
