"""叙事质量中台 Phase 4：跨故事回归集、回归长跑与留出门禁。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.test_narrative_quality_platform import REWRITTEN_MD, SAMPLE_MD


def _suite_name(prefix: str = "longrun") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _cases(pairs: list[tuple[str, str]]) -> list[dict]:
    return [
        {
            "case_id": f"case_{index + 1}",
            "title": f"回归故事 {index + 1}",
            "adventure": "一支调查队进入与世隔绝的地点，查清反复出现的异常现象。",
            "tags": ["cosmic_horror", "dark", "investigation"],
            "duration_min": 30,
            "split": split,
        }
        for index, split in enumerate(pairs)
    ]


def _create_suite_api(client: TestClient, cases: list[dict]) -> dict:
    response = client.post(
        "/api/v1/quality-platform/regression-suites",
        json={
            "name": _suite_name(),
            "description": "跨故事回归长跑测试",
            "cases": cases,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_regression_suite_normalization_and_api(client: TestClient) -> None:
    from app.domain.narrative_quality_platform import normalize_regression_cases

    cases = normalize_regression_cases(
        [
            {
                "title": "雾港信标",
                "adventure": "查清停摆信标的异常。",
                "tags": "cosmic_horror、dark",
                "split": "holdout",
                "duration_min": 45,
            }
        ]
    )
    assert cases[0]["split"] == "holdout"
    assert cases[0]["tags"] == ["cosmic_horror", "dark"]
    assert cases[0]["play_mode"] == "investigation"
    for bad in (
        [],
        [{"title": ""}],
        [{"title": "A", "split": "train"}],
        [
            {"case_id": "dup", "title": "A"},
            {"case_id": "dup", "title": "B"},
        ],
    ):
        with pytest.raises(ValueError):
            normalize_regression_cases(bad)

    name = _suite_name("suite-api")
    payload = {
        "name": name,
        "description": "API 回归集",
        "cases": _cases(["regression", "holdout"]),
    }
    created = client.post("/api/v1/quality-platform/regression-suites", json=payload)
    assert created.status_code == 200, created.text
    suite = created.json()
    assert suite["created"] is True
    assert suite["version"] == 1
    assert suite["case_count"] == 2
    suite_id = suite["suite_id"]

    updated = client.post(
        "/api/v1/quality-platform/regression-suites",
        json={
            **payload,
            "cases": _cases(["regression", "regression", "holdout"]),
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["created"] is False
    assert updated.json()["suite_id"] == suite_id
    assert updated.json()["version"] == 2
    assert updated.json()["case_count"] == 3

    listing = client.get("/api/v1/quality-platform/regression-suites")
    assert listing.status_code == 200
    assert any(item["suite_id"] == suite_id for item in listing.json()["items"])
    detail = client.get(f"/api/v1/quality-platform/regression-suites/{suite_id}")
    assert detail.status_code == 200
    assert detail.json()["name"] == name
    missing = client.get("/api/v1/quality-platform/regression-suites/999999")
    assert missing.status_code == 404

    invalid = client.post(
        "/api/v1/quality-platform/regression-suites",
        json={"name": "x", "cases": [{"title": "缺名称校验"}]},
    )
    assert invalid.status_code == 422


def test_regression_run_baseline_then_paired_promote(client: TestClient) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    experience = client.post(
        "/api/v1/quality-platform/experiences",
        json={
            "dimension": "content_fidelity",
            "pattern_key": f"longrun_promote_{uuid.uuid4().hex[:8]}",
            "pattern": "回归长跑测试经验",
            "principle": "核心机制必须在真相与线索中兑现",
            "constraint_text": "标题暗示的核心机制必须在开场、真相、线索与结局中出现",
            "status": "active",
            "source": "curated_test",
        },
    ).json()
    exp_id = experience["experience_id"]
    suite = _create_suite_api(client, _cases(["regression", "holdout"]))

    def generator(case: dict, context: dict) -> str:
        # 无经验基线输出弱稿；active 经验上下文输出改进稿。
        return REWRITTEN_MD if context.get("experience_mode") == "active" else SAMPLE_MD

    service = NarrativeRegressionService(generator=generator)
    baseline_run = service.enqueue_run(
        suite["suite_id"], experience_mode="none", use_llm=False
    )
    assert baseline_run["status"] == "pending"
    baseline = service.execute_run(baseline_run["run_id"])
    assert baseline["status"] == "completed", baseline["last_error"]
    base_result = baseline["result"]
    assert base_result["decision"] == "baseline"
    assert base_result["experience_mode"] == "none"
    assert base_result["active_experience_context"]["count"] == 0
    assert len(base_result["cases"]) == 2
    assert all(item["status"] == "completed" for item in base_result["cases"])
    base_eval_id = base_result["cases"][0]["evaluation_id"]
    artifact = service.get_run(baseline_run["run_id"])
    assert artifact["active_experience_fingerprint"] == ""
    # 制品元数据记录回归血缘与无经验基线模式。
    platform = service.platform
    artifact_row = platform.get_artifact(
        int(base_result["cases"][0]["artifact_id"])
    )
    assert artifact_row["metadata"]["regression_split"] == "regression"
    assert artifact_row["metadata"]["experience_mode"] == "none"

    candidate_run = service.enqueue_run(
        suite["suite_id"],
        baseline_run_id=baseline_run["run_id"],
        experience_mode="active",
        use_llm=False,
    )
    candidate = service.execute_run(candidate_run["run_id"])
    assert candidate["status"] == "completed", candidate["last_error"]
    result = candidate["result"]
    assert result["decision"] == "promote"
    assert result["comparison"]["overall_decision"] == "promote"
    assert result["comparison"]["guard"]["holdout_present"] is True
    assert result["baseline_run_id"] == baseline_run["run_id"]
    assert len(result["paired_case_ids"]) == 2
    assert result["baseline_evaluation_ids"]
    assert result["comparison"]["splits"]["regression"]["decision"] == "promote"
    assert result["comparison"]["splits"]["holdout"]["decision"] == "promote"
    assert result["active_experience_context"]["count"] >= 1
    assert result["active_experience_context"]["fingerprint"]
    assert exp_id in result["active_experience_context"]["experience_ids"]
    candidate_artifact = platform.get_artifact(
        int(result["cases"][0]["artifact_id"])
    )
    assert candidate_artifact["metadata"]["experience_mode"] == "active"
    assert candidate_artifact["metadata"]["active_experience_fingerprint"] == (
        result["active_experience_context"]["fingerprint"]
    )
    assert candidate_artifact["metadata"]["regression_run_id"] == candidate_run["run_id"]

    # API 可查询运行列表与详情。
    runs = client.get(
        "/api/v1/quality-platform/regression-runs",
        params={"suite_id": suite["suite_id"]},
    )
    assert runs.status_code == 200
    run_ids = [item["run_id"] for item in runs.json()["items"]]
    assert baseline_run["run_id"] in run_ids
    assert candidate_run["run_id"] in run_ids
    detail = client.get(
        f"/api/v1/quality-platform/regression-runs/{candidate_run['run_id']}"
    )
    assert detail.status_code == 200
    assert detail.json()["result"]["decision"] == "promote"
    # 已完成运行不能重复执行。
    again = client.post(
        f"/api/v1/quality-platform/regression-runs/{candidate_run['run_id']}/execute"
    )
    assert again.status_code == 409

    client.patch(
        f"/api/v1/quality-platform/experiences/{exp_id}",
        json={"status": "retired", "note": "测试清理"},
    )


def test_regression_holdout_guard_blocks_overfit_promotion(client: TestClient) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    suite = _create_suite_api(
        client, _cases(["regression", "regression", "holdout"])
    )

    def generator(case: dict, context: dict) -> str:
        active = context.get("experience_mode") == "active"
        if case["split"] == "regression":
            return REWRITTEN_MD if active else SAMPLE_MD
        # 留出集在 active 下反而变差，模拟对回归集过拟合。
        return SAMPLE_MD if active else REWRITTEN_MD

    service = NarrativeRegressionService(generator=generator)
    baseline = service.execute_run(
        service.enqueue_run(
            suite["suite_id"], experience_mode="none", use_llm=False
        )["run_id"]
    )
    assert baseline["status"] == "completed"
    experience = client.post(
        "/api/v1/quality-platform/experiences",
        json={
            "dimension": "narrative_craft",
            "pattern_key": f"overfit_{uuid.uuid4().hex[:8]}",
            "pattern": "过拟合保护测试经验",
            "principle": "保持跨故事泛化",
            "constraint_text": "结构约束不应只对单一题材有效",
            "status": "candidate",
            "source": "curated_test",
        },
    ).json()
    exp_id = experience["experience_id"]
    candidate = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            baseline_run_id=baseline["run_id"],
            experience_mode="active",
            use_llm=False,
            apply_rollout=True,
            experience_ids=[exp_id],
        )["run_id"]
    )
    assert candidate["status"] == "completed", candidate["last_error"]
    result = candidate["result"]
    # 整体提升但留出集明显回退 → 触发留出集回滚保护。
    assert result["decision"] == "rollback"
    assert result["comparison"]["overall_decision"] == "promote"
    assert result["comparison"]["guard"]["holdout_decision"] == "rollback"
    assert any("留出集" in reason for reason in result["reasons"])
    assert result["rollout"]["decision"] == "rollback"
    rows = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "candidate", "limit": 200},
    ).json()["items"]
    assert any(item["experience_id"] == exp_id for item in rows)
    client.patch(
        f"/api/v1/quality-platform/experiences/{exp_id}",
        json={"status": "retired", "note": "测试清理"},
    )


def test_holdout_guard_blocks_promote_on_small_negative_delta() -> None:
    from app.domain.narrative_quality_platform import (
        finalize_suite_regression_decision,
    )

    overall = {"decision": "promote", "reasons": ["整体平均分提升 6.0"]}
    splits = {
        "regression": {
            "samples": 2,
            "decision": "promote",
            "score_delta": 9.0,
            "pass_rate_delta": 0.0,
            "hard_failed_delta": 0,
        },
        "holdout": {
            "samples": 1,
            "decision": "reject",
            "score_delta": -1.0,
            "pass_rate_delta": 0.0,
            "hard_failed_delta": 0,
        },
    }
    final = finalize_suite_regression_decision(overall, splits)
    assert final["decision"] == "reject"
    assert final["guard"]["overfit_blocked"] is True
    assert any("过拟合" in reason for reason in final["reasons"])

    # 留出集无回退但未达 promote 阈值（正增益）时允许 promote。
    splits["holdout"] = {
        "samples": 1,
        "decision": "reject",
        "score_delta": 1.0,
        "pass_rate_delta": 0.0,
        "hard_failed_delta": 0,
    }
    allowed = finalize_suite_regression_decision(overall, splits)
    assert allowed["decision"] == "promote"
    assert allowed["guard"]["overfit_blocked"] is False


def test_regression_rollout_promote_and_rollback_with_audit(
    client: TestClient,
) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService

    experience = client.post(
        "/api/v1/quality-platform/experiences",
        json={
            "dimension": "content_fidelity",
            "pattern_key": f"rollout_longrun_{uuid.uuid4().hex[:8]}",
            "pattern": "长跑流转测试经验",
            "principle": "核心机制须兑现",
            "constraint_text": "标题机制必须在真相与结局中运作",
            "status": "candidate",
            "source": "curated_test",
        },
    ).json()
    exp_id = experience["experience_id"]
    suite = _create_suite_api(client, _cases(["regression", "holdout"]))

    promote_generator = lambda case, context: (
        REWRITTEN_MD if context.get("experience_mode") == "active" else SAMPLE_MD
    )
    service = NarrativeRegressionService(generator=promote_generator)
    baseline = service.execute_run(
        service.enqueue_run(
            suite["suite_id"], experience_mode="none", use_llm=False
        )["run_id"]
    )
    promoted = service.execute_run(
        service.enqueue_run(
            suite["suite_id"],
            baseline_run_id=baseline["run_id"],
            experience_mode="active",
            use_llm=False,
            apply_rollout=True,
            experience_ids=[exp_id],
        )["run_id"]
    )
    assert promoted["result"]["decision"] == "promote"
    rollout = promoted["result"]["rollout"]
    assert rollout["updated"] == 1
    assert rollout["items"][0]["after"] == "active"
    active = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "active", "limit": 200},
    ).json()["items"]
    row = next(item for item in active if item["experience_id"] == exp_id)
    assert "rollout promote" in row["review_history"][-1]["note"]

    # 反向构造：active 经验反而变差，触发 rollback → retired。
    rollback_generator = lambda case, context: (
        SAMPLE_MD if context.get("experience_mode") == "active" else REWRITTEN_MD
    )
    reverse_service = NarrativeRegressionService(generator=rollback_generator)
    reverse_baseline = reverse_service.execute_run(
        reverse_service.enqueue_run(
            suite["suite_id"], experience_mode="none", use_llm=False
        )["run_id"]
    )
    rolled_back = reverse_service.execute_run(
        reverse_service.enqueue_run(
            suite["suite_id"],
            baseline_run_id=reverse_baseline["run_id"],
            experience_mode="active",
            use_llm=False,
            apply_rollout=True,
            experience_ids=[exp_id],
        )["run_id"]
    )
    assert rolled_back["result"]["decision"] == "rollback"
    rb_rollout = rolled_back["result"]["rollout"]
    assert rb_rollout["items"][0]["after"] == "retired"
    retired = client.get(
        "/api/v1/quality-platform/experiences",
        params={"status": "retired", "limit": 200},
    ).json()["items"]
    retired_row = next(
        item for item in retired if item["experience_id"] == exp_id
    )
    assert "rollout rollback" in retired_row["review_history"][-1]["note"]


def test_regression_scheduler_interval_and_worker(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.application.narrative_regression_service import (
        NarrativeRegressionService,
        NarrativeRegressionWorker,
    )
    from app.config import settings

    suite = _create_suite_api(client, _cases(["regression"]))
    monkeypatch.setattr(settings, "narrative_regression_suite_id", suite["suite_id"])
    monkeypatch.setattr(settings, "narrative_regression_interval_seconds", 3600.0)
    monkeypatch.setattr(settings, "narrative_regression_use_llm", False)
    monkeypatch.setattr(settings, "narrative_regression_auto_rollout", False)
    monkeypatch.setattr(settings, "narrative_regression_experience_mode", "active")

    service = NarrativeRegressionService(generator=lambda case, context: SAMPLE_MD)
    worker = NarrativeRegressionWorker(interval=1.0, service=service)
    outcome = worker.run_once()
    assert outcome["tick"]["scheduled"] is True
    assert outcome["run"] is not None
    assert outcome["run"]["status"] == "completed"
    assert outcome["run"]["trigger"] == "schedule"
    assert outcome["run"]["result"]["decision"] == "baseline"

    tick_again = service.scheduler_tick()
    assert tick_again["scheduled"] is False
    assert tick_again["reason"] == "interval_not_due"

    monkeypatch.setattr(settings, "narrative_regression_suite_id", 0)
    assert service.scheduler_tick()["reason"] == "suite_not_configured"


def test_regression_default_generator_rejects_mock_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.application.narrative_regression_service import NarrativeRegressionService
    from app.config import settings

    suite = _create_suite_api(client, _cases(["regression"]))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    service = NarrativeRegressionService()
    queued = client.post(
        "/api/v1/quality-platform/regression-runs",
        json={"suite_id": suite["suite_id"], "experience_mode": "none", "use_llm": False},
    )
    assert queued.status_code == 200, queued.text
    run_id = queued.json()["run_id"]
    # 通过 API 同步执行：mock 环境显式失败，不静默产出 mock 结果。
    executed = client.post(
        f"/api/v1/quality-platform/regression-runs/{run_id}/execute"
    )
    assert executed.status_code == 200, executed.text
    data = executed.json()
    assert data["status"] == "failed"
    assert "拒绝静默回退 mock" in data["last_error"]
    assert data["result"]["decision"] == "failed"
    assert data["result"]["cases"][0]["status"] == "failed"

    # 入队接口本身不执行，保持 pending。
    pending = service.enqueue_run(
        suite["suite_id"], experience_mode="none", use_llm=False
    )
    assert pending["status"] == "pending"


def test_layered_story_accepts_explicit_experience_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.application.story_generator_service import StoryGeneratorService

    calls: list[str] = []

    def boom(_cls=None):
        calls.append("read")
        raise AssertionError("显式传入上下文时不应再读取 active 经验")

    monkeypatch.setattr(
        StoryGeneratorService,
        "_quality_experience_context",
        staticmethod(boom),
    )
    story = StoryGeneratorService().generate_layered_story(
        ruleset_id="coc7e",
        ruleset_version="1.0",
        character_schema_version="1.0",
        tags=["cosmic_horror", "dark", "investigation"],
        difficulty="standard",
        duration_min=30,
        title="显式上下文测试",
        play_mode="investigation",
        quality_experience_context={
            "schema_version": "narrative_platform.v1",
            "count": 0,
            "fingerprint": "",
            "constraints": [],
            "prompt": "",
        },
    )
    assert story["title"] == "显式上下文测试"
    assert calls == []
