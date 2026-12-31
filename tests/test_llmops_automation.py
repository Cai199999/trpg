"""P2-2 评测/LLMOps 自动化测试：版本化、rubric 校准隔离、canary 回滚、任务排队。"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.application.llmops_service import LLMOpsService
from app.domain.errors import GameError
from app.domain.llmops import (
    assign_canary_variant,
    evaluate_canary_rollback,
    evaluate_eval_quota,
    evaluate_rubric_calibration,
)
from app.infrastructure.db.models import LlmopsEvalJob, utcnow
from app.infrastructure.db.session import db_session


def test_dataset_and_baseline_versioning_repeatability() -> None:
    service = LLMOpsService()
    items = [
        {"sample_id": "s1", "prompt": "a", "expected": "x"},
        {"sample_id": "s2", "prompt": "b", "expected": "y"},
    ]
    first = service.register_dataset_version(
        "story_smoke", items, note="v1", created_by="tester"
    )
    assert first["version"] == "v1"
    assert first["reused"] is False
    assert first["item_count"] == 2
    # 相同内容不同顺序：摘要一致 → 幂等复用，不产生新版本。
    second = service.register_dataset_version(
        "story_smoke", list(reversed(items))
    )
    assert second["reused"] is True
    assert second["id"] == first["id"]
    # 内容变化：版本递增并归档旧版本。
    third = service.register_dataset_version(
        "story_smoke", [*items, {"sample_id": "s3"}]
    )
    assert third["version"] == "v2"
    assert third["id"] != first["id"]
    listed = service.list_dataset_versions(dataset_key="story_smoke")
    by_version = {row["version"]: row for row in listed["items"]}
    assert by_version["v1"]["status"] == "archived"
    assert by_version["v2"]["status"] == "active"
    detail = service.get_dataset_version(third["id"])
    assert len(detail["items"]) == 3

    payload = {
        "generated_at": "2026-12-31T00:00:00",
        "tier": "story_30",
        "provider": "openai_compatible",
        "model": "deepseek-flash",
        "mock": False,
        "rooms_completed": 4,
        "summary": {"completion_rate": 1.0, "contradictions": 0},
        "hard_flywheel": {"passed": True},
    }
    baseline = service.register_baseline_version(
        "story_30",
        payload,
        dataset_version_id=third["id"],
        activate=True,
        note="base",
    )
    assert baseline["version"] == "v1"
    assert baseline["status"] == "active"
    assert baseline["dataset_version_id"] == third["id"]
    assert baseline["metrics"]["completion_rate"] == 1.0
    assert "max_completion_drop" in baseline["thresholds"]
    reused = service.register_baseline_version("story_30", dict(payload))
    assert reused["reused"] is True
    changed = dict(payload)
    changed["summary"] = {"completion_rate": 0.75, "contradictions": 2}
    candidate = service.register_baseline_version("story_30", changed)
    assert candidate["version"] == "v2"
    assert candidate["status"] == "candidate"
    service.activate_baseline_version(candidate["id"])
    diff = service.compare_baseline_versions(baseline["id"], candidate["id"])
    assert diff["metric_delta"]["completion_rate"] == -0.25
    assert diff["same_digest"] is False
    mock_baseline = service.register_baseline_version(
        "story_30", {**payload, "mock": True, "summary": {"completion_rate": 0.5}}
    )
    try:
        service.activate_baseline_version(mock_baseline["id"])
        raise AssertionError("mock baseline must not activate")
    except GameError as exc:
        assert exc.code == "LLMOPS_BASELINE_MOCK"


def _calibration_samples(offset: float = 0.0) -> list[dict]:
    dims = ("coherence", "consistency", "relevance")
    samples = []
    for index in range(6):
        human = {dim: 4.0 for dim in dims}
        evaluator = {
            dim: max(1.0, min(5.0, 4.0 + offset)) for dim in dims
        }
        samples.append(
            {
                "sample_id": f"cal_{index}",
                "human_scores": human,
                "evaluator_scores": evaluator,
                "human_winner": "A" if index % 2 == 0 else "B",
                "evaluator_winner": "A" if index % 2 == 0 else "B",
            }
        )
    return samples


def test_rubric_calibration_pass_fail_and_isolation() -> None:
    service = LLMOpsService()
    dims = ["coherence", "consistency", "relevance"]
    good = service.run_rubric_calibration(
        "rubric_smoke",
        _calibration_samples(0.0),
        evaluator_model="judge-model",
        generator_model="story-model",
        dimensions=dims,
        min_samples=4,
        runtime_sample_ids=["other_1"],
    )
    assert good["passed"] is True
    assert good["isolation_ok"] is True
    assert good["agreement_rate"] == 1.0
    assert good["mae"] == 0.0
    assert good["status"] == "pending_review"
    reviewed = service.review_rubric_calibration(
        good["id"], approve=True, reviewer="lead", note="ok"
    )
    assert reviewed["status"] == "approved"

    bad = service.run_rubric_calibration(
        "rubric_smoke",
        _calibration_samples(2.0),
        evaluator_model="judge-model",
        generator_model="story-model",
        dimensions=dims,
        min_samples=4,
    )
    assert bad["passed"] is False
    assert bad["status"] == "failed"
    assert any("mae_above_threshold" in item for item in bad["report"]["reasons"])
    try:
        service.review_rubric_calibration(bad["id"], approve=True)
        raise AssertionError("failed calibration must fail closed")
    except GameError as exc:
        assert exc.code == "LLMOPS_CALIBRATION_NOT_PASSED"

    overlapped = service.run_rubric_calibration(
        "rubric_smoke",
        _calibration_samples(0.0),
        evaluator_model="judge-model",
        generator_model="story-model",
        dimensions=dims,
        min_samples=4,
        runtime_sample_ids=["cal_0"],
    )
    assert overlapped["passed"] is False
    assert overlapped["isolation_ok"] is False
    assert any(
        "calibration_runtime_overlap" in item
        for item in overlapped["report"]["reasons"]
    )
    not_blind = service.run_rubric_calibration(
        "rubric_smoke",
        _calibration_samples(0.0),
        evaluator_model="judge-model",
        generator_model="story-model",
        dimensions=dims,
        blind=False,
    )
    assert not_blind["isolation_ok"] is False
    same_model = service.run_rubric_calibration(
        "rubric_smoke",
        _calibration_samples(0.0),
        evaluator_model="deepseek-flash",
        generator_model="deepseek-flash",
        dimensions=dims,
        require_distinct_model=True,
    )
    assert same_model["passed"] is False
    assert any(
        "evaluator_same_model_as_generator" in item
        for item in same_model["report"]["reasons"]
    )

    # 纯函数边界：样本不足失败关闭。
    report = evaluate_rubric_calibration(
        _calibration_samples(0.0)[:1],
        dimensions=dims,
        min_samples=4,
        min_agreement=0.6,
        max_mae=0.75,
    )
    assert report["passed"] is False
    assert any("insufficient_samples" in item for item in report["reasons"])


def test_canary_stable_bucket_auto_rollback_and_promote_gate() -> None:
    service = LLMOpsService()
    first = assign_canary_variant(
        experiment_id="exp-a", unit_id=7, traffic_percent=50.0
    )
    again = assign_canary_variant(
        experiment_id="exp-a", unit_id="7", traffic_percent=50.0
    )
    assert first["variant"] == again["variant"]
    assert first["bucket"] == again["bucket"]
    assert assign_canary_variant(
        experiment_id="exp-a", unit_id=7, traffic_percent=0.0
    )["variant"] == "baseline"
    assert assign_canary_variant(
        experiment_id="exp-a", unit_id=7, traffic_percent=100.0
    )["variant"] == "candidate"

    # 样本不足时保持，不回滚。
    keep = evaluate_canary_rollback(
        [
            {"variant": "baseline", "score": 0.9, "passed": True},
            {"variant": "candidate", "score": 0.1, "passed": False},
        ],
        min_samples_per_variant=4,
        max_score_drop=0.1,
        max_pass_rate_drop=0.05,
        max_hard_fail_rate_increase=0.02,
        max_error_rate_increase=0.02,
    )
    assert keep["rollback"] is False
    assert keep["insufficient_samples"] is True

    created = service.create_canary_experiment(
        "canary-rollback",
        traffic_percent=100.0,
        thresholds={
            "min_samples_per_variant": 2,
            "max_score_drop": 0.1,
            "max_pass_rate_drop": 0.05,
            "max_hard_fail_rate_increase": 0.0,
            "max_error_rate_increase": 0.0,
        },
    )
    assert created["status"] == "running"
    assert service.assign_canary("canary-rollback", 5)["variant"] == "candidate"
    for unit in (1, 2):
        service.record_canary_observation(
            "canary-rollback",
            unit_id=unit,
            variant="baseline",
            score=0.9,
            passed=True,
        )
    for unit in (3, 4):
        service.record_canary_observation(
            "canary-rollback",
            unit_id=unit,
            variant="candidate",
            score=0.5,
            passed=False,
        )
    detail = service.get_canary_experiment("canary-rollback")
    assert detail["status"] == "rolled_back"
    assert "score_drop" in detail["rollback_reason"]
    assert detail["evaluation"]["rollback"] is True
    # 自动回滚后新流量全部回到基线。
    assert service.assign_canary("canary-rollback", 6)["variant"] == "baseline"
    try:
        service.promote_canary("canary-rollback")
        raise AssertionError("rolled back canary must not promote")
    except GameError as exc:
        assert exc.code == "LLMOPS_CANARY_STATE_INVALID"

    service.create_canary_experiment(
        "canary-promote",
        traffic_percent=100.0,
        thresholds={"min_samples_per_variant": 2},
    )
    try:
        service.promote_canary("canary-promote")
        raise AssertionError("insufficient samples must not promote")
    except GameError as exc:
        assert exc.code == "LLMOPS_CANARY_INSUFFICIENT_SAMPLES"
    for unit in range(1, 5):
        variant = "baseline" if unit <= 2 else "candidate"
        service.record_canary_observation(
            "canary-promote",
            unit_id=unit,
            variant=variant,
            score=0.9,
            passed=True,
        )
    promoted = service.promote_canary("canary-promote", note="ok")
    assert promoted["status"] == "promoted"
    assert service.assign_canary("canary-promote", 99)["variant"] == "candidate"


def test_eval_job_persistence_quota_queue_retry_and_cancel() -> None:
    state = {"tokens": 0, "cost": 0.0}
    service = LLMOpsService(
        usage_provider=lambda _since: {
            "tokens": state["tokens"],
            "cost_usd": state["cost"],
        }
    )
    low_quota = evaluate_eval_quota(
        spent_tokens=100, quota_tokens=100
    )
    assert low_quota["allowed"] is False

    queued = service.enqueue_eval_job(
        "echo",
        {"value": 1},
        quota_tokens=100,
        idempotency_key="idem-1",
        priority=10,
    )
    assert queued["status"] == "queued"
    reused = service.enqueue_eval_job(
        "echo", {"value": 2}, idempotency_key="idem-1"
    )
    assert reused["reused"] is True
    assert reused["id"] == queued["id"]

    # 额度用尽：新任务入队即 waiting_quota，不失败。
    state["tokens"] = 120
    waiting = service.enqueue_eval_job(
        "echo", {"value": 3}, quota_tokens=100, priority=5
    )
    assert waiting["status"] == "waiting_quota"
    assert "quota_tokens_exceeded" in waiting["quota_reason"]
    # 额度仍不足时 run_once 不会执行等待中的任务，即使目标已到重试时间。
    with db_session() as session:
        session.execute(
            update(LlmopsEvalJob)
            .where(LlmopsEvalJob.id == waiting["id"])
            .values(available_at=utcnow() - timedelta(seconds=5))
        )
    assert service.run_once_eval_job(lambda payload: {"echo": payload}) is None
    assert service.get_eval_job(waiting["id"])["status"] == "waiting_quota"

    # 额度恢复：等待任务刷新为 queued 并被领取执行，结果持久化。
    state["tokens"] = 0
    with db_session() as session:
        session.execute(
            update(LlmopsEvalJob)
            .where(LlmopsEvalJob.id.in_([queued["id"], waiting["id"]]))
            .values(available_at=utcnow() - timedelta(seconds=5))
        )
    executed = service.run_once_eval_job(lambda payload: {"echo": payload})
    assert executed is not None
    assert executed["status"] == "done"
    assert executed["result"] == {"echo": {"value": 3}}
    assert service.get_eval_job(waiting["id"])["status"] == "done"

    # 剩余 queued 任务也能继续执行。
    done = service.run_once_eval_job(lambda payload: {"echo": payload})
    assert done is not None and done["id"] == queued["id"]
    assert done["status"] == "done"
    assert done["result"]["echo"]["value"] == 1

    # 失败重试：第一次执行抛错 -> queued，第二次成功。
    calls = {"count": 0}

    def flaky(payload):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("boom")
        return {"ok": True}

    job = service.enqueue_eval_job("flaky", {}, max_attempts=2)
    first_try = service.run_once_eval_job(flaky)
    assert first_try is not None
    assert first_try["status"] == "queued"
    assert first_try["attempts"] == 1
    assert "boom" in first_try["last_error"]
    second_try = service.run_once_eval_job(flaky)
    assert second_try is not None and second_try["id"] == job["id"]
    assert second_try["status"] == "done"
    assert second_try["attempts"] == 2

    # 死信：持续失败达到最大次数进入 failed。
    dead = service.enqueue_eval_job("dead", {}, max_attempts=1)

    def always_fail(_payload):
        raise RuntimeError("dead-letter")

    failed = service.run_once_eval_job(always_fail)
    assert failed is not None and failed["id"] == dead["id"]
    assert failed["status"] == "failed"

    # 取消 queued 任务 + 租约过期回收。
    cancellable = service.enqueue_eval_job("echo", {})
    cancelled = service.cancel_eval_job(cancellable["id"])
    assert cancelled["status"] == "cancelled"
    stale = service.enqueue_eval_job("echo", {}, max_attempts=2)
    with db_session() as session:
        session.execute(
            update(LlmopsEvalJob)
            .where(LlmopsEvalJob.id == stale["id"])
            .values(
                status="processing",
                attempts=1,
                locked_by="dead-worker",
                locked_at=utcnow() - timedelta(hours=1),
            )
        )
    recovered = service.run_once_eval_job(lambda payload: {"ok": True})
    assert recovered is not None and recovered["id"] == stale["id"]
    assert recovered["status"] == "done"


def test_threshold_review_records_decision_and_api_smoke(client: TestClient) -> None:
    service = LLMOpsService()
    report = {
        "generated_at": "2026-12-31T00:00:00+00:00",
        "summary": {"total": 1, "threshold_review_count": 1},
        "baselines": [
            {
                "name": "v4_story_30",
                "thresholds": {
                    "max_recall_drop": {
                        "metric": "required_fact_recall_avg",
                        "current_threshold": 0.05,
                        "suggested_threshold": 0.15,
                        "review_recommended": True,
                        "basis": "max(current, 1.5 × std)",
                        "sample_count": 4,
                        "std": 0.1,
                    }
                },
            }
        ],
    }
    kept = service.record_threshold_review(
        calibration_report=report, approve=False, note="先观察"
    )
    assert kept["decision"] == "kept"
    assert kept["applied"] is False
    applied = service.record_threshold_review(
        calibration_report=report, approve=True, note="应用复核", reviewer="lead"
    )
    assert applied["decision"] == "applied"
    assert (
        applied["authoritative_overrides"]["v4_story_30"]["max_recall_drop"][
            "suggested_threshold"
        ]
        == 0.15
    )
    empty = service.record_threshold_review(
        calibration_report={"baselines": [], "summary": {}}, approve=True
    )
    assert empty["decision"] == "no_changes"
    reviews = service.list_threshold_reviews()
    assert len(reviews["items"]) == 3

    # API 冒烟：版本登记/查询、校准失败关闭、canary 创建与评估、任务入队。
    response = client.post(
        "/api/v1/quality-platform/llmops/datasets",
        json={"dataset_key": "api_ds", "items": [{"id": "a"}]},
    )
    assert response.status_code == 200
    assert response.json()["version"] == "v1"
    response = client.post(
        "/api/v1/quality-platform/llmops/baselines",
        json={
            "baseline_key": "api_base",
            "payload": {"model": "deepseek-flash", "summary": {"x": 1}},
            "activate": True,
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    response = client.post(
        "/api/v1/quality-platform/llmops/rubric-calibrations",
        json={
            "calibration_key": "api_cal",
            "evaluator_model": "judge",
            "dimensions": ["coherence"],
            "samples": [
                {
                    "sample_id": "s1",
                    "human_scores": {"coherence": 4},
                    "evaluator_scores": {"coherence": 4},
                }
            ],
            "min_samples": 1,
        },
    )
    assert response.status_code == 200
    assert response.json()["passed"] is True
    response = client.post(
        "/api/v1/quality-platform/llmops/canaries",
        json={"experiment_id": "api_canary", "traffic_percent": 100},
    )
    assert response.status_code == 200
    response = client.get(
        "/api/v1/quality-platform/llmops/canaries/api_canary/assign",
        params={"unit_id": "u1"},
    )
    assert response.status_code == 200
    assert response.json()["variant"] == "candidate"
    response = client.post(
        "/api/v1/quality-platform/llmops/eval-jobs",
        json={"kind": "noop", "payload": {"a": 1}},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    response = client.get("/api/v1/quality-platform/llmops/eval-jobs")
    assert response.status_code == 200
    assert response.json()["items"]
    response = client.post(
        "/api/v1/quality-platform/llmops/threshold-reviews",
        json={"approve": False, "note": "api"},
    )
    assert response.status_code == 200
    assert response.json()["decision"] in {"kept", "no_changes", "applied"}
