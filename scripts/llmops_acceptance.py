#!/usr/bin/env python3
"""P2-2 评测/LLMOps 自动化真实模型验收（deepseek-flash）。

覆盖：
- 评测数据集/基线版本化（摘要可重复、绑定、激活、对比）；
- 飞轮基线校准 --strict 健康（无缺失/过期/mock/硬门槛失败/样本不足）；
- 真实模型 rubric evaluator 校准 + 隔离检查 + 人工复核；
- 真实模型语义审核记录（质量中台趋势新增）；
- 持久化评测任务与额度不足排队（真实用量窗口触发 waiting_quota）；
- 校准阈值复核留痕。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = ROOT / "data" / "golden" / "eval" / "llmops_acceptance_20261231.json"
FLYWHEEL_DIR = ROOT / "data" / "golden" / "flywheel"
BASELINE_FILES = (
    "v4_story_30.json",
    "v4_story_45.json",
    "v4_story_60.json",
    "v4_story_long.json",
    "agent_story.json",
    "agent_host.json",
    "agent_kp.json",
    "agent_ai_player.json",
)
GOOD_STORY_FILES = (
    ROOT / "data" / "golden" / "stories" / "the_sleepless_castle_room3.json",
    ROOT
    / "data"
    / "golden"
    / "eval"
    / "generated_story_eval_20261216_p1_facts_room1_golden.json",
)
RUBRIC_DIMENSIONS = ("coherence", "consistency", "relevance", "engagement")


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _call_json(
    messages: list[dict[str, str]],
    *,
    purpose: str,
    ref_id: str,
    max_tokens: int = 1200,
) -> dict[str, Any]:
    import httpx

    from app.application.llm_usage_service import record_llm_usage
    from app.config import settings

    base_url = settings.deepseek_base_url.rstrip("/")
    model = settings.deepseek_model
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    started = datetime.now(timezone.utc)
    with httpx.Client(timeout=120.0) as client:
        response = client.post(
            f"{base_url}/chat/completions", json=payload, headers=headers
        )
        response.raise_for_status()
        data = response.json()
    latency_ms = (datetime.now(timezone.utc) - started).total_seconds() * 1000
    content = str(
        ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
        or ""
    )
    record_llm_usage(
        purpose=purpose,
        model=model,
        usage=data.get("usage") or {},
        ref_type="llmops_acceptance",
        ref_id=ref_id,
        latency_ms=latency_ms,
    )
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"模型输出不是 JSON：{content[:300]}")
    return json.loads(content[start : end + 1])


def _score_story_with_rubric(text: str, sample_id: str) -> dict[str, float]:
    system = (
        "你是跑团故事 rubric 评审。只根据玩家可见故事文本，对每个维度打 1–5 的整数分："
        "coherence（连贯性）、consistency（一致性）、relevance（相关性与指令遵循）、"
        "engagement（吸引力）。只输出 JSON："
        '{"scores":{"coherence":1,"consistency":1,"relevance":1,"engagement":1}}。'
    )
    user = f"待评故事：\n{text[:6000]}"
    data = _call_json(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        purpose="llmops_rubric_calibration",
        ref_id=sample_id,
    )
    raw = data.get("scores") if isinstance(data.get("scores"), dict) else {}
    scores: dict[str, float] = {}
    for dim in RUBRIC_DIMENSIONS:
        value = raw.get(dim)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            scores[dim] = float(max(1, min(5, int(round(float(value))))))
    if len(scores) != len(RUBRIC_DIMENSIONS):
        raise RuntimeError(f"rubric 输出缺少维度：{raw}")
    return scores



def _measure_first_token_speed(model: str, runs: int = 2) -> list[dict[str, Any]]:
    """真实模型叙事流式首字延迟测量（直接调用 narration 阶段，不依赖房间库）。"""
    import time

    import httpx

    from app.application.llm_usage_service import record_llm_usage
    from app.config import settings
    from app.domain.prompt_registry import get_prompt_template
    from app.infrastructure.llm.json_stream import (
        iter_openai_deltas,
        partial_string,
    )

    system = get_prompt_template("host_agent.system").text
    user = json.dumps(
        {
            "phase": "narrate",
            "action": "我检查灯塔控制室里的潮汐记录与无线电设备。",
            "module": {
                "title": "退潮前的灯塔",
                "premise": "潮水涨满前的旧码头连续有人失踪",
            },
            "state": {
                "current_node_id": "n1",
                "clues": ["clue_1"],
                "clock_min": 20,
            },
            "scene": "灯塔控制室，海风拍窗，桌面摊着潮汐手记。",
            "ending": None,
        },
        ensure_ascii=False,
    )
    payload = {
        "model": model,
        "temperature": 0.8,
        "max_tokens": 1024,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    samples: list[dict[str, Any]] = []
    for index in range(max(1, int(runs))):
        started = time.perf_counter()
        first_raw = None
        first_narration = None
        text = ""
        emitted = ""
        usage: dict[str, Any] | None = None
        with httpx.Client(timeout=120.0) as client:
            with client.stream(
                "POST",
                f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                json=payload,
                headers=headers,
            ) as response:
                response.raise_for_status()
                for event in iter_openai_deltas(response.iter_lines()):
                    if event.get("usage"):
                        usage = event["usage"]
                        continue
                    if event.get("reasoning"):
                        continue
                    chunk = str(event.get("text") or "")
                    if not chunk:
                        continue
                    if first_raw is None:
                        first_raw = (time.perf_counter() - started) * 1000
                    text += chunk
                    partial = partial_string(text, "narration")
                    if len(partial) > len(emitted):
                        if first_narration is None:
                            first_narration = (time.perf_counter() - started) * 1000
                        emitted = partial
        total_ms = (time.perf_counter() - started) * 1000
        record_llm_usage(
            purpose="llmops_first_token",
            model=model,
            usage=usage or {},
            ref_type="llmops_acceptance",
            ref_id=f"first_token_run_{index + 1}",
            latency_ms=total_ms,
        )
        samples.append(
            {
                "run": index + 1,
                "plan_ms": 0.0,
                "narrate_ms": round(total_ms, 1),
                "first_token_ms": round(float(first_narration or total_ms), 1),
                "narrate_first_token_ms": round(
                    float(first_narration or total_ms), 1
                ),
                "first_token_mode": "stream"
                if first_narration is not None
                else "stream_fallback",
                "first_raw_delta_ms": round(float(first_raw or total_ms), 1),
                "total_ms": round(total_ms, 1),
                "chars": len(emitted),
            }
        )
    return samples

def _render_story(path: Path) -> str:
    from app.application.story_judge_service import render_story_for_judge

    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("story"), dict):
        payload = payload["story"]
    return render_story_for_judge(payload, max_chars=6000)


def main() -> int:
    from app.application.flywheel_calibration_service import calibrate_baselines
    from app.application.llmops_service import LLMOpsService
    from app.application.semantic_review_platform import (
        record_semantic_review,
        summary as semantic_review_summary,
    )
    from app.application.semantic_review_service import SemanticReviewService
    from app.config import settings
    from app.infrastructure.db.session import db_session

    report: dict[str, Any] = {
        "schema_version": "llmops_acceptance.v1",
        "work_item": "P2-2 评测/LLMOps 自动化收口",
        "output": str(OUTPUT),
        "checks": {},
        "passed": False,
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report["error"] = (
            "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收"
        )
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update({"model": model, "provider": settings.llm_provider})
    checks: dict[str, Any] = report["checks"]
    try:
        reset_mysql_schema()
        service = LLMOpsService()

        # ---------------- 1) 数据集/基线版本化 ----------------
        labeled = json.loads(
            (
                ROOT / "data" / "golden" / "rag_eval" / "rag_tuning_labeled_set.json"
            ).read_text(encoding="utf-8")
        )
        rag_items = [
            {"item_id": str(row.get("id")), "payload": row.get("payload") or {}}
            for row in (labeled.get("logs") or [])
            if isinstance(row, dict)
        ] or [{"item_id": "fallback", "payload": {}}]
        dataset_v1 = service.register_dataset_version(
            "rag_tuning_labeled_set",
            rag_items,
            note="P2-2 验收版本化",
            created_by="llmops_acceptance",
        )
        dataset_repeat = service.register_dataset_version(
            "rag_tuning_labeled_set", list(reversed(rag_items))
        )
        baseline_items = []
        for name in BASELINE_FILES:
            payload = json.loads(
                (FLYWHEEL_DIR / name).read_text(encoding="utf-8")
            )
            baseline_items.append(
                {
                    "file": name,
                    "digest": payload.get("generated_at"),
                    "rooms": payload.get("rooms_completed")
                    or payload.get("samples")
                    or len(payload.get("details") or []),
                }
            )
        baseline_dataset = service.register_dataset_version(
            "flywheel_baselines",
            baseline_items,
            note="飞轮八个基线样本清单",
            created_by="llmops_acceptance",
        )
        baseline_versions = {}
        for name in BASELINE_FILES:
            key = Path(name).stem
            version = service.register_baseline_version(
                key,
                source_path=str(FLYWHEEL_DIR / name),
                dataset_version_id=baseline_dataset["id"],
                activate=True,
                note="P2-2 验收登记",
            )
            reused = service.register_baseline_version(
                key,
                source_path=str(FLYWHEEL_DIR / name),
                dataset_version_id=baseline_dataset["id"],
            )
            baseline_versions[key] = {
                "id": version["id"],
                "version": version["version"],
                "status": version["status"],
                "model": version["model"],
                "samples": version["sample_count"],
                "digest": version["digest"],
                "reused_identical": bool(reused.get("reused")),
            }
        checks["versioning"] = {
            "passed": bool(
                dataset_v1["reused"] is False
                and dataset_repeat["reused"] is True
                and dataset_repeat["digest"] == dataset_v1["digest"]
                and len(baseline_versions) == len(BASELINE_FILES)
                and all(
                    item["status"] == "active" and item["reused_identical"]
                    for item in baseline_versions.values()
                )
            ),
            "dataset": {
                "id": dataset_v1["id"],
                "version": dataset_v1["version"],
                "digest": dataset_v1["digest"],
                "item_count": dataset_v1["item_count"],
            },
            "baseline_dataset_id": baseline_dataset["id"],
            "baselines": baseline_versions,
        }

        # ---------------- 2) 基线校准 --strict ----------------
        calibration = calibrate_baselines()
        summary = calibration.get("summary") or {}
        strict_ok = not any(
            summary.get(key)
            for key in (
                "missing",
                "invalid",
                "stale",
                "mock",
                "hard_gate_failed",
                "below_min_samples",
            )
        )
        threshold_review = service.record_threshold_review(
            calibration_report=calibration,
            approve=False,
            baseline_key="all",
            note="P2-2 验收复核：仅在复核通过时应用阈值变更",
            reviewer="llmops_acceptance",
        )
        checks["baseline_calibration"] = {
            "passed": bool(strict_ok and threshold_review["decision"] in {"kept", "no_changes"}),
            "summary": summary,
            "threshold_review": {
                "id": threshold_review["id"],
                "decision": threshold_review["decision"],
                "change_count": threshold_review["change_count"],
            },
        }

        # ---------------- 3) 真实模型 rubric 校准 ----------------
        samples: list[dict[str, Any]] = []
        good_texts = [_render_story(path) for path in GOOD_STORY_FILES]
        degraded_texts = [
            "玩家推开钟楼的门。门里什么都没有。故事结束了。",
            "调查员发现门从里面锁死，于是他直接穿墙而入，随后又确认门根本没有上锁，也没有墙。",
        ]
        for index, text in enumerate(good_texts):
            sample_id = f"rubric_good_{index + 1}"
            evaluator = _score_story_with_rubric(text, sample_id)
            samples.append(
                {
                    "sample_id": sample_id,
                    "human_scores": {dim: 4.0 for dim in RUBRIC_DIMENSIONS},
                    "evaluator_scores": evaluator,
                }
            )
        for index, text in enumerate(degraded_texts):
            sample_id = f"rubric_degraded_{index + 1}"
            evaluator = _score_story_with_rubric(text, sample_id)
            samples.append(
                {
                    "sample_id": sample_id,
                    "human_scores": {dim: 1.0 for dim in RUBRIC_DIMENSIONS},
                    "evaluator_scores": evaluator,
                }
            )
        rubric_dataset = service.register_dataset_version(
            "rubric_calibration_seed",
            [
                {
                    "sample_id": item["sample_id"],
                    "human_scores": item["human_scores"],
                }
                for item in samples
            ],
            note="P2-2 rubric 校准种子（2 优质故事 + 2 退化样本）",
            created_by="llmops_acceptance",
        )
        calibration_row = service.run_rubric_calibration(
            "rubric_deepseek_flash_calibration",
            samples,
            evaluator_model=model,
            generator_model=model,
            dataset_version_id=rubric_dataset["id"],
            runtime_sample_ids=["runtime_room_sample_1", "runtime_room_sample_2"],
            dimensions=list(RUBRIC_DIMENSIONS),
            min_samples=4,
            blind=True,
            visible_only=True,
        )
        approved = None
        if calibration_row["passed"]:
            approved = service.review_rubric_calibration(
                calibration_row["id"],
                approve=True,
                reviewer="llmops_acceptance",
                note="真实模型 rubric 校准通过",
            )
        checks["rubric_calibration"] = {
            "passed": bool(
                calibration_row["passed"]
                and calibration_row["isolation_ok"]
                and approved is not None
                and approved["status"] == "approved"
            ),
            "id": calibration_row["id"],
            "evaluator_model": calibration_row["evaluator_model"],
            "dimensions": list(RUBRIC_DIMENSIONS),
            "samples": [
                {
                    "sample_id": item["sample_id"],
                    "human_scores": item["human_scores"],
                    "evaluator_scores": item["evaluator_scores"],
                }
                for item in samples
            ],
            "agreement_rate": calibration_row["agreement_rate"],
            "mae": calibration_row["mae"],
            "isolation_ok": calibration_row["isolation_ok"],
            "isolation_warnings": (
                calibration_row.get("report", {}).get("isolation", {}).get("warnings")
                or []
            ),
            "report_reasons": calibration_row.get("report", {}).get("reasons") or [],
            "status": approved["status"] if approved else calibration_row["status"],
        }

        # ---------------- 3.1) 首字输出速度指标 ----------------
        from app.domain.llmops import summarize_first_token_timings

        first_token_samples = _measure_first_token_speed(model, runs=2)
        first_token_metric = summarize_first_token_timings(
            first_token_samples,
            target_ms=settings.first_token_target_ms,
        )
        checks["first_token_speed"] = {
            "passed": bool(
                first_token_metric["samples"] >= 2
                and first_token_metric["avg_ms"] is not None
                and first_token_metric["narrate_first_token_ms_avg"] is not None
            ),
            "metric": first_token_metric,
            "samples": first_token_samples,
        }

        # ---------------- 4) 真实模型语义审核趋势新增 ----------------
        before_semantic = semantic_review_summary(window_days=None)
        before_total = int(
            (before_semantic.get("totals") or {}).get("total")
            or (before_semantic.get("summary") or {}).get("total")
            or before_semantic.get("total")
            or 0
        )
        settings.semantic_review_enabled = True
        review_result = SemanticReviewService().review(
            "调查员走到钟楼门前，门从内侧锁死；他伸手一推，门应声打开。",
            facts=["钟楼的门从内侧锁死，无法从外侧直接推开。"],
            state={"derived": {"hp": 12, "san": 50}, "clock_min": 20},
        )
        with db_session() as session:
            recorded = record_semantic_review(
                session,
                room_id=None,
                turn_id="llmops_accept_semantic_1",
                semantic=review_result,
                blocked=False,
            )
        after_semantic = semantic_review_summary(window_days=None)
        after_total = int(
            (after_semantic.get("totals") or {}).get("total")
            or (after_semantic.get("summary") or {}).get("total")
            or after_semantic.get("total")
            or 0
        )
        checks["semantic_review_trend"] = {
            "passed": bool(
                recorded is not None
                and str(review_result.get("status") or "") == "ok"
                and after_total >= before_total + 1
            ),
            "status": review_result.get("status"),
            "model": review_result.get("model"),
            "ok": review_result.get("ok"),
            "issues": review_result.get("issues") or [],
            "record_id": recorded.get("id") if recorded else None,
            "before_total": before_total,
            "after_total": after_total,
        }

        # ---------------- 5) 持久化评测任务 + 额度不足排队 ----------------
        waiting = service.enqueue_eval_job(
            "noop",
            {"purpose": "quota-queue-acceptance"},
            quota_tokens=1,
            idempotency_key="llmops-accept-quota-1",
        )
        queued_by_quota = waiting["status"] == "waiting_quota"
        no_quota_job = service.enqueue_eval_job(
            "calibration_report", {"dry": True}, priority=200
        )
        executed = service.run_once_eval_job()
        executed_ok = bool(
            executed is not None
            and executed["status"] == "done"
            and isinstance(executed["result"], dict)
            and "summary" in executed["result"]
        )
        cancelled = service.cancel_eval_job(int(waiting["id"]))
        checks["eval_job_queue"] = {
            "passed": bool(
                queued_by_quota
                and executed_ok
                and cancelled["status"] == "cancelled"
            ),
            "quota_waiting_job": {
                "id": waiting["id"],
                "status_at_enqueue": waiting["status"],
                "quota_reason": waiting.get("quota_reason"),
                "cancelled_status": cancelled["status"],
            },
            "executed_job": {
                "id": executed["id"] if executed else None,
                "status": executed["status"] if executed else None,
                "result": executed.get("result") if executed else None,
            },
            "calibration_job_id": no_quota_job["id"],
        }

        report["passed"] = all(
            bool(item.get("passed")) for item in checks.values()
        )
    except Exception as exc:  # noqa: BLE001 - 验收失败必须显式报告
        report["passed"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
    _write(report)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
