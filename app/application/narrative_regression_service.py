"""叙事质量中台·回归长跑：跨故事回归集、周期复测与留出门禁。

闭环：
- 回归集保存多条结构化新故事用例（regression / holdout 划分）；
- 每次运行按指定经验模式（active 注入 / none 无经验基线）生成故事并用评测
  子中台评测，逐用例保留制品与评测血缘；
- 与基线运行按 case_id 配对对比，叠加留出集门禁后给出 promote / reject /
  rollback，可选自动推进经验卡生命周期；
- 调度器按配置周期创建运行，默认关闭以免未经配置消耗真实模型额度；
- 真实模型不可用（mock/缺 Key）时显式失败，不静默回退 mock。
"""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select

from app.application.llm_usage_service import (
    llm_usage_context,
    summarize_llm_usage,
)
from app.application.mode_config import default_eval_ruleset_id
from app.application.narrative_data_platform import NarrativeDataPlatform
from app.application.narrative_eval_platform import PROMPT_VERSION
from app.application.narrative_experience_service import NarrativeExperienceService
from app.application.narrative_platform import NarrativeQualityPlatformService
from app.config import settings
from app.domain.errors import GameError
from app.domain.narrative_quality_platform import (
    PLATFORM_SCHEMA_VERSION,
    RUBRIC_VERSION,
    compute_story_diversity,
    evaluate_diversity_guard,
    finalize_suite_regression_decision,
    normalize_regression_cases,
    render_story_sheet_markdown,
)
from app.infrastructure.db.models import (
    NarrativeExperienceAttribution,
    NarrativeHoldoutArchive,
    NarrativeRegressionRun,
    NarrativeRegressionSuite,
    utcnow,
)
from app.infrastructure.db.session import db_session

RUN_SCHEMA_VERSION = "narrative_regression_run.v1"
EMPTY_EXPERIENCE_CONTEXT: dict[str, Any] = {
    "schema_version": PLATFORM_SCHEMA_VERSION,
    "rubric_version": RUBRIC_VERSION,
    "count": 0,
    "fingerprint": "",
    "constraints": [],
    "prompt": "",
}
CaseGenerator = Callable[[dict[str, Any], dict[str, Any]], Any]


def _iso(value: Any) -> str:
    return value.isoformat() if getattr(value, "isoformat", None) else str(value or "")


def _as_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if getattr(value, "tzinfo", None) is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def summarize_consistency_samples(
    case_results: list[dict[str, Any]],
) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    repairs_total = 0
    samples = 0
    for case in case_results or []:
        if not isinstance(case, dict):
            continue
        for sample in case.get("samples") or []:
            if not isinstance(sample, dict) or sample.get("status") != "completed":
                continue
            samples += 1
            status = str(sample.get("consistency_revision_status") or "not_requested")
            status_counts[status] = status_counts.get(status, 0) + 1
            repairs_total += int(sample.get("quality_repairs_count") or 0)
            for action in sample.get("quality_repair_actions") or []:
                key = str(action or "")
                if key:
                    action_counts[key] = action_counts.get(key, 0) + 1
    return {
        "samples": samples,
        "consistency_revision_status_counts": dict(sorted(status_counts.items())),
        "quality_repairs_total": repairs_total,
        "quality_repair_action_counts": dict(sorted(action_counts.items())),
    }


def classify_regression_failure(error: str) -> str:
    """给回归生成失败分类，区分输出语法、网络/接口、截断与其他。"""
    text = str(error or "").lower()
    if any(
        marker in text
        for marker in (
            "json 解析失败",
            "jsondecode",
            "expecting ",
            "delimiter",
            "阶段模型输出不是 json",
            "阶段模型未返回 json",
        )
    ):
        return "json_syntax"
    if any(
        marker in text
        for marker in (
            "name resolution",
            "temporary failure",
            "timed out",
            "timeout",
            "connection",
            "network",
            "payment required",
            "429",
            "502",
            "503",
            "504",
            "ssl",
        )
    ):
        return "network_or_api"
    if "截断" in text or "finish_reason=length" in text:
        return "truncated"
    return "other"


class NarrativeRegressionService:
    def __init__(
        self,
        *,
        data_platform: NarrativeDataPlatform | None = None,
        experience_service: NarrativeExperienceService | None = None,
        platform: NarrativeQualityPlatformService | None = None,
        generator: CaseGenerator | None = None,
    ) -> None:
        self.data = data_platform or NarrativeDataPlatform()
        self.experiences = experience_service or NarrativeExperienceService(
            self.data
        )
        self.platform = platform or NarrativeQualityPlatformService(
            data_platform=self.data
        )
        self._generator = generator

    # -------------------- 回归集 --------------------

    def create_or_update_suite(
        self,
        *,
        name: str,
        description: str = "",
        cases: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if len(clean_name) < 2:
            raise GameError(
                "NARRATIVE_REGRESSION_SUITE_INVALID",
                "回归集名称至少 2 个字符",
                422,
            )
        try:
            normalized = normalize_regression_cases(cases)
        except ValueError as exc:
            raise GameError(
                "NARRATIVE_REGRESSION_SUITE_INVALID", str(exc), 422
            ) from exc
        now = utcnow()
        with db_session() as session:
            row = session.scalar(
                select(NarrativeRegressionSuite).where(
                    NarrativeRegressionSuite.name == clean_name
                )
            )
            created = row is None
            if row is None:
                row = NarrativeRegressionSuite(
                    name=clean_name,
                    description=str(description or "").strip(),
                    version=1,
                    cases_json=normalized,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.description = str(description or "").strip()
                row.cases_json = normalized
                row.version = int(row.version or 1) + 1
                row.updated_at = now
            session.flush()
            return {**self._suite_dict(row), "created": created}

    def get_suite(self, suite_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(NarrativeRegressionSuite, int(suite_id))
            if row is None:
                raise GameError(
                    "NARRATIVE_REGRESSION_SUITE_NOT_FOUND", "回归集不存在", 404
                )
            return self._suite_dict(row)

    def list_suites(self, limit: int = 50) -> dict[str, Any]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(NarrativeRegressionSuite)
                    .order_by(NarrativeRegressionSuite.id.desc())
                    .limit(max(1, min(int(limit), 200)))
                ).all()
            )
            return {
                "schema_version": PLATFORM_SCHEMA_VERSION,
                "items": [self._suite_dict(row) for row in rows],
            }

    # -------------------- 运行 --------------------

    def enqueue_run(
        self,
        suite_id: int,
        *,
        baseline_run_id: int | None = None,
        experience_mode: str = "active",
        use_llm: bool | None = None,
        apply_rollout: bool = False,
        experience_ids: list[int] | None = None,
        trigger: str = "manual",
        samples_per_case: int | None = None,
        include_holdout: bool = True,
        playtest_turns: int | None = None,
    ) -> dict[str, Any]:
        self.get_suite(suite_id)
        mode = str(experience_mode or "active").strip().lower()
        if mode not in {"active", "none"}:
            raise GameError(
                "NARRATIVE_REGRESSION_MODE_INVALID",
                "experience_mode 只支持 active 或 none",
                422,
            )
        samples_value = (
            int(samples_per_case)
            if samples_per_case is not None
            else int(settings.narrative_regression_samples_per_case or 1)
        )
        if samples_value < 1 or samples_value > 10:
            raise GameError(
                "NARRATIVE_REGRESSION_SAMPLES_INVALID",
                "samples_per_case 需在 1-10 之间",
                422,
            )
        playtest_value = (
            int(playtest_turns)
            if playtest_turns is not None
            else int(settings.narrative_playtest_default_turns or 0)
        )
        if playtest_value < 0 or playtest_value > int(
            settings.narrative_playtest_max_turns or 8
        ):
            raise GameError(
                "NARRATIVE_REGRESSION_PLAYTEST_INVALID",
                "playtest_turns 超出允许范围",
                422,
            )
        resolved_baseline = None
        if baseline_run_id is not None:
            baseline = self.get_run(int(baseline_run_id))
            if baseline["suite_id"] != int(suite_id):
                raise GameError(
                    "NARRATIVE_REGRESSION_BASELINE_INVALID",
                    "基线运行不属于同一回归集",
                    422,
                )
            if baseline["status"] != "completed":
                raise GameError(
                    "NARRATIVE_REGRESSION_BASELINE_INVALID",
                    "基线运行尚未完成",
                    422,
                )
            resolved_baseline = int(baseline_run_id)
        payload = {
            "suite_id": int(suite_id),
            "baseline_run_id": resolved_baseline,
            "experience_mode": mode,
            "use_llm": use_llm,
            "apply_rollout": bool(apply_rollout),
            "experience_ids": [
                int(item)
                for item in (experience_ids or [])
                if int(item or 0) > 0
            ],
            "samples_per_case": samples_value,
            "include_holdout": bool(include_holdout),
            "playtest_turns": playtest_value,
        }
        now = utcnow()
        with db_session() as session:
            row = NarrativeRegressionRun(
                suite_id=int(suite_id),
                status="pending",
                trigger=str(trigger or "manual")[:24],
                baseline_run_id=resolved_baseline,
                experience_mode=mode,
                active_experience_fingerprint="",
                payload_json=payload,
                result_json={},
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return self._run_dict(row)

    def get_run(self, run_id: int) -> dict[str, Any]:
        with db_session() as session:
            row = session.get(NarrativeRegressionRun, int(run_id))
            if row is None:
                raise GameError(
                    "NARRATIVE_REGRESSION_RUN_NOT_FOUND", "回归运行不存在", 404
                )
            return self._run_dict(row)

    def list_runs(
        self,
        *,
        suite_id: int | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(NarrativeRegressionRun).order_by(
                NarrativeRegressionRun.id.desc()
            )
            if suite_id is not None:
                query = query.where(NarrativeRegressionRun.suite_id == int(suite_id))
            if status:
                query = query.where(NarrativeRegressionRun.status == str(status))
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 200)))).all()
            )
            return {
                "schema_version": PLATFORM_SCHEMA_VERSION,
                "items": [self._run_dict(row) for row in rows],
            }

    @staticmethod
    def _aggregate_case_samples(
        case: dict[str, Any],
        samples: list[dict[str, Any]],
        *,
        duration_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """把同一用例的多次独立采样聚合为用例摘要（保留逐样本血缘）。"""
        clean = [
            {key: value for key, value in sample.items() if key != "markdown"}
            for sample in samples
            if isinstance(sample, dict)
        ]
        scores = [
            float(sample["score"])
            for sample in clean
            if isinstance(sample.get("score"), (int, float))
        ]
        evaluation_ids = [
            int(sample["evaluation_id"])
            for sample in clean
            if sample.get("evaluation_id")
        ]
        artifact_ids = [
            int(sample["artifact_id"])
            for sample in clean
            if sample.get("artifact_id")
        ]
        hard_failed: list[str] = []
        for sample in clean:
            for code in sample.get("hard_gate_failed") or []:
                if code not in hard_failed:
                    hard_failed.append(str(code))
        passed_count = sum(1 for sample in clean if sample.get("passed"))
        first = clean[0] if clean else {}
        return {
            "case_id": case.get("case_id"),
            "title": case.get("title"),
            "split": case.get("split"),
            "status": "completed",
            "evaluation_id": evaluation_ids[0] if evaluation_ids else None,
            "artifact_id": artifact_ids[0] if artifact_ids else None,
            "evaluation_ids": evaluation_ids,
            "artifact_ids": artifact_ids,
            "score": round(sum(scores) / len(scores), 2) if scores else None,
            "passed": bool(clean) and passed_count == len(clean),
            "pass_rate": round(passed_count / len(clean), 3) if clean else 0.0,
            "hard_gate_failed": hard_failed,
            "llm_status": first.get("llm_status") or "",
            "llm_model": first.get("llm_model") or "",
            "markdown_chars": (
                round(
                    sum(int(sample.get("markdown_chars") or 0) for sample in clean)
                    / len(clean)
                )
                if clean
                else 0
            ),
            "sample_count": len(clean),
            "samples": clean,
            "quality_repairs_count": sum(
                int(sample.get("quality_repairs_count") or 0)
                for sample in clean
            ),
            "consistency_revision_statuses": sorted(
                {
                    str(sample.get("consistency_revision_status") or "not_requested")
                    for sample in clean
                }
            ),
            "duration_seconds": duration_seconds,
        }

    def execute_run(self, run_id: int) -> dict[str, Any]:
        """执行一次回归运行：生成→评测→配对对比→留出门禁→可选经验卡流转。"""
        with db_session() as session:
            row = session.get(NarrativeRegressionRun, int(run_id))
            if row is None:
                raise GameError(
                    "NARRATIVE_REGRESSION_RUN_NOT_FOUND", "回归运行不存在", 404
                )
            if row.status == "completed":
                raise GameError(
                    "NARRATIVE_REGRESSION_RUN_DONE", "该回归运行已完成", 409
                )
            if row.status == "running":
                raise GameError(
                    "NARRATIVE_REGRESSION_RUN_RUNNING", "该回归运行正在执行", 409
                )
            suite = session.get(NarrativeRegressionSuite, row.suite_id)
            if suite is None:
                raise GameError(
                    "NARRATIVE_REGRESSION_SUITE_NOT_FOUND", "回归集不存在", 404
                )
            suite_dict = self._suite_dict(suite)
            payload = dict(row.payload_json or {})
            mode = str(payload.get("experience_mode") or row.experience_mode or "active")
            all_cases = list(suite_dict.get("cases") or [])
            if not bool(payload.get("include_holdout", True)):
                all_cases = [
                    item
                    for item in all_cases
                    if str(item.get("split") or "regression") != "holdout"
                ]
            if not all_cases:
                raise GameError(
                    "NARRATIVE_REGRESSION_NO_CASES",
                    "当前筛选条件下没有可执行的回归用例",
                    422,
                )
            suite_dict = {**suite_dict, "cases": all_cases, "case_count": len(all_cases)}
            row.status = "running"
            row.started_at = utcnow()
            row.updated_at = utcnow()
            row.last_error = None
            session.flush()

        started_all = time.perf_counter()
        payload_experience_ids = [
            int(item)
            for item in (payload.get("experience_ids") or [])
            if int(item or 0) > 0
        ]
        if mode == "active":
            context = (
                self.experiences.generation_context_for_ids(payload_experience_ids)
                if payload_experience_ids
                else self.experiences.generation_context()
            )
        else:
            context = dict(EMPTY_EXPERIENCE_CONTEXT)
        context_ids = [
            item.get("experience_id")
            for item in context.get("constraints") or []
            if item.get("experience_id") is not None
        ]
        cases = all_cases
        try:
            samples_per_case = int(
                payload.get("samples_per_case")
                or settings.narrative_regression_samples_per_case
                or 1
            )
        except (TypeError, ValueError):
            samples_per_case = 1
        samples_per_case = max(1, min(10, samples_per_case))
        playtest_turns = int(payload.get("playtest_turns") or 0)
        case_results: list[dict[str, Any]] = []
        story_inputs: list[dict[str, Any]] = []
        generated_stories: list[dict[str, Any]] = []
        failure = ""
        for case in cases:
            case_started = time.perf_counter()
            entry: dict[str, Any] = {
                "case_id": case.get("case_id"),
                "title": case.get("title"),
                "split": case.get("split"),
                "status": "pending",
            }
            sample_results: list[dict[str, Any]] = []
            case_markdowns: list[str] = []
            case_story: dict[str, Any] | None = None
            first_case_story: dict[str, Any] | None = None
            for sample_index in range(samples_per_case):
                sample_started = time.perf_counter()
                sample_entry: dict[str, Any] = {
                    "sample_index": sample_index,
                    "status": "pending",
                }
                try:
                    usage_metadata = {
                        "regression_case_id": case.get("case_id"),
                        "regression_sample_index": sample_index,
                        "regression_split": case.get("split"),
                        "experience_mode": mode,
                    }
                    with llm_usage_context(
                        ref_type="narrative_regression_run",
                        ref_id=str(run_id),
                        metadata=usage_metadata,
                    ):
                        raw = self._generate_case(
                            case, context, experience_mode=mode
                        )
                    if isinstance(raw, str):
                        markdown = raw
                        story_meta: dict[str, Any] = {}
                        quality_repairs: list[dict[str, Any]] = []
                        consistency_revision: dict[str, Any] = {}
                    elif isinstance(raw, dict):
                        case_story = raw
                        if sample_index == 0:
                            first_case_story = raw
                        markdown = render_story_sheet_markdown(
                            raw,
                            title=str(case.get("title") or ""),
                            story_source="generated",
                        )
                        quality_repairs = [
                            item
                            for item in (raw.get("quality_repairs") or [])
                            if isinstance(item, dict)
                        ]
                        consistency_revision = (
                            dict(raw.get("consistency_revision"))
                            if isinstance(raw.get("consistency_revision"), dict)
                            else {}
                        )
                        story_meta = {
                            "story_id": str(raw.get("id") or ""),
                            "draft_source": str(raw.get("draft_source") or ""),
                            "quality_repairs_count": len(quality_repairs),
                            "quality_repair_actions": sorted(
                                {
                                    str(item.get("action") or "")
                                    for item in quality_repairs
                                    if item.get("action")
                                }
                            )[:20],
                            "consistency_revision_status": str(
                                consistency_revision.get("status") or ""
                            ),
                            "consistency_revision_changed_keys": list(
                                consistency_revision.get("changed_keys") or []
                            ),
                            "consistency_revision_error": str(
                                consistency_revision.get("error")
                                or consistency_revision.get("reason")
                                or ""
                            )[:300],
                        }
                    else:
                        raise RuntimeError(
                            f"回归生成器返回不支持的类型：{type(raw).__name__}"
                        )
                    with llm_usage_context(
                        ref_type="narrative_regression_run",
                        ref_id=str(run_id),
                        metadata=usage_metadata,
                    ):
                        evaluation = self.platform.evaluate_markdown(
                            markdown,
                            title=str(case.get("title") or ""),
                            source="regression_run",
                            metadata={
                                "regression_suite": suite_dict["name"],
                                "regression_suite_version": suite_dict["version"],
                                "regression_run_id": int(run_id),
                                "regression_case_id": case.get("case_id"),
                                "regression_split": case.get("split"),
                                "regression_sample_index": sample_index,
                                "regression_samples_per_case": samples_per_case,
                                "experience_mode": mode,
                                "active_experience_fingerprint": str(
                                    context.get("fingerprint") or ""
                                ),
                                **story_meta,
                            },
                            use_llm=payload.get("use_llm"),
                        )
                    report = (
                        evaluation.get("report")
                        if isinstance(evaluation.get("report"), dict)
                        else {}
                    )
                    overall = (
                        report.get("overall")
                        if isinstance(report.get("overall"), dict)
                        else {}
                    )
                    llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
                    sample_entry.update(
                        {
                            "status": "completed",
                            "evaluation_id": evaluation.get("evaluation_id"),
                            "artifact_id": evaluation.get("artifact_id"),
                            "score": overall.get("score", evaluation.get("score")),
                            "passed": bool(
                                overall.get("passed", evaluation.get("passed"))
                            ),
                            "hard_gate_failed": list(
                                overall.get("hard_gate_failed") or []
                            ),
                            "llm_status": llm.get("status") or "",
                            "llm_model": llm.get("model") or "",
                            "markdown_chars": len(markdown),
                            "markdown": markdown,
                            "quality_repairs_count": len(quality_repairs),
                            "quality_repair_actions": list(
                                story_meta.get("quality_repair_actions") or []
                            ),
                            "consistency_revision_status": str(
                                consistency_revision.get("status") or ""
                            ),
                            "consistency_revision_changed_keys": list(
                                consistency_revision.get("changed_keys") or []
                            ),
                            "consistency_revision_error": str(
                                consistency_revision.get("error")
                                or consistency_revision.get("reason")
                                or ""
                            )[:300],
                        }
                    )
                    sample_entry["llm_usage"] = summarize_llm_usage(
                        ref_type="narrative_regression_run",
                        ref_id=str(run_id),
                        metadata_filter={
                            "regression_case_id": case.get("case_id"),
                            "regression_sample_index": sample_index,
                        },
                    )
                    case_markdowns.append(markdown)
                    story_inputs.append(
                        {
                            "case_id": str(case.get("case_id") or ""),
                            "sample_index": sample_index,
                            "text": markdown,
                        }
                    )
                except Exception as exc:  # noqa: BLE001 - 显式记录失败并终止后续用例
                    failure_kind = classify_regression_failure(str(exc))
                    failure = (
                        f"用例 {case.get('case_id')} 第 {sample_index + 1} 个样本失败"
                        f"[{failure_kind}]：{str(exc)[:400]}"
                    )
                    sample_entry.update(
                        {
                            "status": "failed",
                            "error": str(exc)[:500],
                            "failure_kind": failure_kind,
                        }
                    )
                    sample_entry["duration_seconds"] = round(
                        time.perf_counter() - sample_started, 2
                    )
                    sample_entry["llm_usage"] = summarize_llm_usage(
                        ref_type="narrative_regression_run",
                        ref_id=str(run_id),
                        metadata_filter={
                            "regression_case_id": case.get("case_id"),
                            "regression_sample_index": sample_index,
                        },
                    )
                    sample_results.append(sample_entry)
                    entry.update(
                        {
                            "status": "failed",
                            "error": str(exc)[:500],
                            "samples": sample_results,
                            "duration_seconds": round(
                                time.perf_counter() - case_started, 2
                            ),
                        }
                    )
                    case_results.append(entry)
                    break
                sample_entry["duration_seconds"] = round(
                    time.perf_counter() - sample_started, 2
                )
                sample_results.append(sample_entry)
            if failure:
                break
            entry = self._aggregate_case_samples(
                case, sample_results, duration_seconds=round(
                    time.perf_counter() - case_started, 2
                )
            )
            case_results.append(entry)
            if first_case_story is not None:
                generated_stories.append(
                    {
                        "case_id": str(case.get("case_id") or ""),
                        "title": str(case.get("title") or ""),
                        "story": first_case_story,
                        "artifact_id": entry.get("artifact_id"),
                        "evaluation_id": entry.get("evaluation_id"),
                    }
                )

        if failure:
            for item in case_results:
                for sample in item.get("samples") or []:
                    if isinstance(sample, dict):
                        sample.pop("markdown", None)
            result_payload = {
                "schema_version": RUN_SCHEMA_VERSION,
                "platform_schema_version": PLATFORM_SCHEMA_VERSION,
                "rubric_version": RUBRIC_VERSION,
                "prompt_version": PROMPT_VERSION,
                "suite": {
                    "suite_id": suite_dict["suite_id"],
                    "name": suite_dict["name"],
                    "version": suite_dict["version"],
                    "cases_total": len(cases),
                },
                "experience_mode": mode,
                "active_experience_context": {
                    "count": context.get("count", 0),
                    "fingerprint": context.get("fingerprint", ""),
                    "experience_ids": context_ids,
                },
                "cases": case_results,
                "cases_completed": sum(
                    1 for item in case_results if item["status"] == "completed"
                ),
                "error": failure,
                "error_kind": failure_kind if "failure_kind" in locals() else classify_regression_failure(failure),
                "decision": "failed",
                "reasons": [failure],
                "llm_usage": summarize_llm_usage(
                    ref_type="narrative_regression_run",
                    ref_id=str(run_id),
                ),
            }
            with db_session() as session:
                row = session.get(NarrativeRegressionRun, int(run_id))
                if row is not None:
                    row.status = "failed"
                    row.last_error = failure[:1000]
                    row.result_json = result_payload
                    row.active_experience_fingerprint = str(
                        context.get("fingerprint") or ""
                    )[:32]
                    row.completed_at = utcnow()
                    row.updated_at = utcnow()
                    session.flush()
            return self.get_run(int(run_id))

        candidate_evaluation_ids = [
            int(evaluation_id)
            for item in case_results
            for evaluation_id in (
                item.get("evaluation_ids")
                or ([item["evaluation_id"]] if item.get("evaluation_id") else [])
            )
            if evaluation_id
        ]
        baseline = self._resolve_baseline(suite_dict["suite_id"], payload, int(run_id))
        comparison: dict[str, Any] = {}
        paired_case_ids: list[str] = []
        paired_baseline_ids: list[int] = []
        paired_candidate_ids: list[int] = []
        decision = "baseline"
        reasons = ["首次回归运行已建立基线；后续运行将与本次配对对比"]
        guard: dict[str, Any] = {}
        if baseline is not None:
            baseline_cases = {
                str(item.get("case_id")): item
                for item in ((baseline.get("result") or {}).get("cases") or [])
                if isinstance(item, dict)
                and (item.get("evaluation_ids") or item.get("evaluation_id"))
            }
            split_baseline: dict[str, list[int]] = {}
            split_candidate: dict[str, list[int]] = {}
            for item in case_results:
                base = baseline_cases.get(str(item.get("case_id")))
                candidate_case_ids = [
                    int(value)
                    for value in (
                        item.get("evaluation_ids")
                        or ([item["evaluation_id"]] if item.get("evaluation_id") else [])
                    )
                    if value
                ]
                if not base or not candidate_case_ids:
                    continue
                baseline_case_ids = [
                    int(value)
                    for value in (
                        base.get("evaluation_ids")
                        or ([base["evaluation_id"]] if base.get("evaluation_id") else [])
                    )
                    if value
                ]
                paired_case_ids.append(str(item["case_id"]))
                paired_baseline_ids.extend(baseline_case_ids)
                paired_candidate_ids.extend(candidate_case_ids)
                split = str(item.get("split") or "regression")
                split_baseline.setdefault(split, []).extend(baseline_case_ids)
                split_candidate.setdefault(split, []).extend(candidate_case_ids)
            if paired_baseline_ids:
                overall = self.experiences.compare_evaluation_sets(
                    paired_baseline_ids, paired_candidate_ids
                )
                split_decisions: dict[str, dict[str, Any]] = {}
                for split in sorted(set(split_baseline) & set(split_candidate)):
                    compared = self.experiences.compare_evaluation_sets(
                        split_baseline[split], split_candidate[split]
                    )
                    split_decisions[split] = {
                        "samples": compared["candidate"]["samples"],
                        "baseline_samples": compared["baseline"]["samples"],
                        "decision": compared["decision"],
                        "reasons": compared["reasons"],
                        "score_delta": compared["delta"]["score_delta"],
                        "pass_rate_delta": compared["delta"]["pass_rate_delta"],
                        "hard_failed_delta": compared["delta"]["hard_failed_delta"],
                        "baseline_average_score": compared["baseline"][
                            "average_score"
                        ],
                        "candidate_average_score": compared["candidate"][
                            "average_score"
                        ],
                        "baseline_pass_rate": compared["baseline"]["pass_rate"],
                        "candidate_pass_rate": compared["candidate"]["pass_rate"],
                        "statistics": compared.get("statistics") or {},
                        "ignored_dimension_drops": list(
                            compared.get("ignored_dimension_drops") or []
                        ),
                    }
                final = finalize_suite_regression_decision(
                    overall, split_decisions
                )
                decision = str(final.get("decision") or "reject")
                reasons = list(final.get("reasons") or [])
                guard = dict(final.get("guard") or {})
                comparison = {
                    "overall": overall,
                    "splits": split_decisions,
                    "decision": decision,
                    "overall_decision": final.get("overall_decision"),
                    "reasons": reasons,
                    "guard": guard,
                }
            else:
                reasons = ["基线运行没有与本回归集可配对的用例评测，已按新基线处理"]

        candidate_diversity = compute_story_diversity(story_inputs)
        baseline_story_inputs: list[dict[str, Any]] = []
        if baseline is not None:
            for case_entry in (baseline.get("result") or {}).get("cases") or []:
                if not isinstance(case_entry, dict):
                    continue
                case_id = str(case_entry.get("case_id") or "")
                samples = [
                    sample
                    for sample in (case_entry.get("samples") or [])
                    if isinstance(sample, dict)
                ]
                if not samples and case_entry.get("artifact_id"):
                    samples = [
                        {
                            "artifact_id": case_entry.get("artifact_id"),
                            "sample_index": 0,
                        }
                    ]
                for sample in samples:
                    artifact_id = sample.get("artifact_id")
                    if not artifact_id:
                        continue
                    artifact = self.data.get_artifact(int(artifact_id))
                    if not artifact or not artifact.get("markdown"):
                        continue
                    baseline_story_inputs.append(
                        {
                            "case_id": case_id,
                            "sample_index": sample.get("sample_index"),
                            "text": artifact["markdown"],
                        }
                    )
        baseline_diversity = (
            compute_story_diversity(baseline_story_inputs)
            if baseline_story_inputs
            else {}
        )
        diversity_guard = evaluate_diversity_guard(
            candidate_diversity,
            baseline_diversity,
            similarity_limit=float(
                settings.narrative_regression_diversity_similarity_limit or 0.75
            ),
            delta_limit=float(
                settings.narrative_regression_diversity_delta_limit or 0.2
            ),
        )
        diversity_payload = {
            "candidate": candidate_diversity,
            "baseline": baseline_diversity,
            "guard": diversity_guard,
        }
        if diversity_guard.get("blocked") and decision == "promote":
            decision = "reject"
            diversity_reason = "多样性门禁阻断 promote：" + "；".join(
                str(item) for item in diversity_guard.get("reasons") or []
            )
            reasons = reasons + [diversity_reason]
            if comparison:
                comparison["decision"] = decision
                comparison["reasons"] = reasons
                comparison["diversity_guard"] = diversity_guard

        playtests: list[dict[str, Any]] = []
        playtest_error = ""
        if playtest_turns > 0 and generated_stories:
            from app.application.narrative_playtest_service import (
                NarrativePlaytestService,
            )

            try:
                playtest_service = NarrativePlaytestService()
            except Exception as exc:  # noqa: BLE001
                playtest_service = None
                playtest_error = str(exc)[:400]
            if playtest_service is not None:
                for story_item in generated_stories:
                    try:
                        with llm_usage_context(
                            ref_type="narrative_regression_run",
                            ref_id=str(run_id),
                            metadata={
                                "regression_case_id": story_item.get("case_id"),
                                "regression_playtest": True,
                            },
                        ):
                            report = playtest_service.run_playtest(
                                story_item["story"],
                                title=str(story_item.get("title") or ""),
                                turns=playtest_turns,
                                artifact_id=story_item.get("artifact_id"),
                                evaluation_id=story_item.get("evaluation_id"),
                                regression_run_id=int(run_id),
                                case_id=str(story_item.get("case_id") or ""),
                            )
                        playtests.append(
                            {
                                "playtest_id": report.get("playtest_id"),
                                "case_id": story_item.get("case_id"),
                                "status": "completed",
                                "turns": (report.get("metrics") or {}).get("turns"),
                                "red_line_failed": list(
                                    report.get("red_line_failed") or []
                                ),
                                "metrics": dict(report.get("metrics") or {}),
                            }
                        )
                    except Exception as exc:  # noqa: BLE001
                        playtests.append(
                            {
                                "case_id": story_item.get("case_id"),
                                "status": "failed",
                                "error": str(exc)[:400],
                            }
                        )

        rollout: dict[str, Any] = {
            "apply": bool(payload.get("apply_rollout")),
            "decision": decision,
            "experience_ids": [],
            "updated": 0,
            "items": [],
        }
        if payload.get("apply_rollout"):
            if decision in {"promote", "rollback"}:
                selected = [
                    int(item)
                    for item in (payload.get("experience_ids") or [])
                    if int(item or 0) > 0
                ] or [int(item) for item in context_ids if int(item or 0) > 0]
                if selected:
                    apply_result = self.data.apply_experience_rollout(
                        selected, decision, "；".join(reasons)
                    )
                    rollout = {
                        "apply": True,
                        "decision": decision,
                        "reason": "；".join(reasons),
                        "experience_ids": selected,
                        **apply_result,
                    }
                else:
                    rollout["skipped_reason"] = "no_experience_ids"
            else:
                rollout["skipped_reason"] = f"decision_{decision}"

        total_seconds = round(time.perf_counter() - started_all, 2)
        result_payload = {
            "schema_version": RUN_SCHEMA_VERSION,
            "platform_schema_version": PLATFORM_SCHEMA_VERSION,
            "rubric_version": RUBRIC_VERSION,
            "prompt_version": PROMPT_VERSION,
            "suite": {
                "suite_id": suite_dict["suite_id"],
                "name": suite_dict["name"],
                "version": suite_dict["version"],
                "cases_total": len(cases),
            },
            "experience_mode": mode,
            "samples_per_case": samples_per_case,
            "include_holdout": bool(payload.get("include_holdout", True)),
            "playtest_turns": playtest_turns,
            "active_experience_context": {
                "count": context.get("count", 0),
                "fingerprint": context.get("fingerprint", ""),
                "experience_ids": context_ids,
            },
            "cases": case_results,
            "diversity": diversity_payload,
            "consistency": summarize_consistency_samples(case_results),
            "playtests": playtests,
            "playtest_error": playtest_error,
            "candidate_evaluation_ids": candidate_evaluation_ids,
            "baseline_run_id": baseline.get("run_id") if baseline else None,
            "baseline_experience_fingerprint": (
                baseline.get("active_experience_fingerprint", "") if baseline else ""
            ),
            "paired_case_ids": paired_case_ids,
            "baseline_evaluation_ids": paired_baseline_ids,
            "candidate_paired_evaluation_ids": paired_candidate_ids,
            "comparison": comparison,
            "decision": decision,
            "recommendation": decision,
            "reasons": reasons,
            "rollout": rollout,
            "llm_usage": summarize_llm_usage(
                ref_type="narrative_regression_run",
                ref_id=str(run_id),
            ),
            "timings": {"total_seconds": total_seconds},
        }
        with db_session() as session:
            row = session.get(NarrativeRegressionRun, int(run_id))
            if row is not None:
                row.status = "completed"
                row.baseline_run_id = baseline.get("run_id") if baseline else None
                row.active_experience_fingerprint = str(
                    context.get("fingerprint") or ""
                )[:32]
                row.result_json = result_payload
                row.last_error = None
                row.completed_at = utcnow()
                row.updated_at = utcnow()
                session.flush()
        return self.get_run(int(run_id))

    def run_next_pending(self) -> dict[str, Any] | None:
        with db_session() as session:
            row = session.scalar(
                select(NarrativeRegressionRun)
                .where(NarrativeRegressionRun.status == "pending")
                .order_by(NarrativeRegressionRun.id)
                .limit(1)
            )
            if row is None:
                return None
            run_id = row.id
        return self.execute_run(run_id)

    def scheduler_tick(self) -> dict[str, Any]:
        """周期检查：到期则创建一次回归运行（不直接执行，由 worker 认领）。"""
        suite_id = int(settings.narrative_regression_suite_id or 0)
        if suite_id <= 0:
            return {"scheduled": False, "reason": "suite_not_configured"}
        try:
            self.get_suite(suite_id)
        except GameError:
            return {"scheduled": False, "reason": "suite_not_found"}
        with db_session() as session:
            in_progress = session.scalar(
                select(NarrativeRegressionRun)
                .where(
                    NarrativeRegressionRun.suite_id == suite_id,
                    NarrativeRegressionRun.status.in_(("pending", "running")),
                )
                .limit(1)
            )
            if in_progress is not None:
                return {
                    "scheduled": False,
                    "reason": "run_in_progress",
                    "run_id": in_progress.id,
                }
            last = session.scalar(
                select(NarrativeRegressionRun)
                .where(
                    NarrativeRegressionRun.suite_id == suite_id,
                    NarrativeRegressionRun.status == "completed",
                )
                .order_by(NarrativeRegressionRun.id.desc())
                .limit(1)
            )
            last_id = last.id if last is not None else None
            last_completed = _as_utc(last.completed_at) if last is not None else None
        interval = float(settings.narrative_regression_interval_seconds or 86400.0)
        if last_completed is not None:
            elapsed = (datetime.now(timezone.utc) - last_completed).total_seconds()
            if elapsed < interval:
                return {
                    "scheduled": False,
                    "reason": "interval_not_due",
                    "last_run_id": last_id,
                    "next_due_seconds": round(interval - elapsed, 1),
                }
        created = self.enqueue_run(
            suite_id,
            experience_mode=str(
                settings.narrative_regression_experience_mode or "active"
            ),
            use_llm=bool(settings.narrative_regression_use_llm),
            apply_rollout=bool(settings.narrative_regression_auto_rollout),
            trigger="schedule",
            samples_per_case=int(settings.narrative_regression_samples_per_case or 1),
            include_holdout=bool(
                settings.narrative_regression_schedule_include_holdout
            ),
        )
        return {"scheduled": True, "run_id": created["run_id"]}

    # -------------------- 生成与基线 --------------------

    def _generate_case(
        self,
        case: dict[str, Any],
        context: dict[str, Any],
        *,
        experience_mode: str,
    ) -> Any:
        if self._generator is not None:
            # 注入生成器（测试/自定义链路）额外可见本次经验模式，便于回放对照。
            return self._generator(case, {**context, "experience_mode": experience_mode})
        return self._default_generate_case(
            case, context, experience_mode=experience_mode
        )

    @staticmethod
    def _default_generate_case(
        case: dict[str, Any],
        context: dict[str, Any],
        *,
        experience_mode: str,
    ) -> dict[str, Any]:
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            raise RuntimeError(
                "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），"
                "回归长跑拒绝静默回退 mock"
            )
        from app.application.story_generator_service import StoryGeneratorService

        explicit_context = dict(context)
        return StoryGeneratorService().generate_layered_story(
            ruleset_id=str(
                case.get("ruleset_id") or default_eval_ruleset_id()
            ),
            ruleset_version=str(case.get("ruleset_version") or "1.0"),
            character_schema_version="1.0",
            tags=list(case.get("tags") or []),
            difficulty=str(case.get("difficulty") or "standard"),
            duration_min=int(case.get("duration_min") or 30),
            title=str(case.get("title") or ""),
            adventure=str(case.get("adventure") or ""),
            play_mode=str(case.get("play_mode") or "investigation"),
            instantiate=True,
            blueprint_version=1,
            force_layered=True,
            use_stage_cache=bool(settings.narrative_regression_use_stage_cache),
            quality_experience_context=explicit_context,
            consistency_review=bool(
                settings.narrative_regression_consistency_review
            ),
        )

    # -------------------- 留出集轮换 --------------------

    def rotate_holdout(
        self,
        suite_id: int,
        *,
        holdout_cases: list[dict[str, Any]],
        reason: str = "",
    ) -> dict[str, Any]:
        """轮换留出集：封存当前 holdout 用例并替换为新用例，版本号递增。"""
        try:
            normalized = normalize_regression_cases(holdout_cases)
        except ValueError as exc:
            raise GameError(
                "NARRATIVE_HOLDOUT_INVALID", str(exc), 422
            ) from exc
        if any(str(item.get("split")) != "holdout" for item in normalized):
            raise GameError(
                "NARRATIVE_HOLDOUT_INVALID",
                "轮换用例的 split 必须全部为 holdout",
                422,
            )
        now = utcnow()
        with db_session() as session:
            row = session.get(NarrativeRegressionSuite, int(suite_id))
            if row is None:
                raise GameError(
                    "NARRATIVE_REGRESSION_SUITE_NOT_FOUND", "回归集不存在", 404
                )
            current_cases = list(row.cases_json or [])
            regression_cases = [
                item
                for item in current_cases
                if str(item.get("split") or "regression") != "holdout"
            ]
            current_holdout = [
                item
                for item in current_cases
                if str(item.get("split") or "regression") == "holdout"
            ]
            kept_ids = {
                str(item.get("case_id") or "") for item in regression_cases
            }
            new_ids = {str(item.get("case_id") or "") for item in normalized}
            if kept_ids & new_ids:
                raise GameError(
                    "NARRATIVE_HOLDOUT_INVALID",
                    "新留出集用例 case_id 与回归用例冲突",
                    422,
                )
            last_archive = session.scalar(
                select(NarrativeHoldoutArchive)
                .where(NarrativeHoldoutArchive.suite_id == int(suite_id))
                .order_by(NarrativeHoldoutArchive.epoch.desc())
                .limit(1)
            )
            epoch = int((last_archive.epoch if last_archive else 0) or 0) + 1
            archived = 0
            if current_holdout:
                session.add(
                    NarrativeHoldoutArchive(
                        suite_id=int(suite_id),
                        suite_version=int(row.version or 1),
                        epoch=epoch,
                        cases_json=current_holdout,
                        reason=str(reason or "")[:500],
                        archived_at=now,
                    )
                )
                archived = len(current_holdout)
            row.cases_json = [*regression_cases, *normalized]
            row.version = int(row.version or 1) + 1
            row.updated_at = now
            session.flush()
            return {
                **self._suite_dict(row),
                "holdout_epoch": epoch,
                "archived_holdout_cases": archived,
            }

    def list_holdout_archive(self, suite_id: int) -> dict[str, Any]:
        with db_session() as session:
            rows = list(
                session.scalars(
                    select(NarrativeHoldoutArchive)
                    .where(NarrativeHoldoutArchive.suite_id == int(suite_id))
                    .order_by(NarrativeHoldoutArchive.id.desc())
                ).all()
            )
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "items": [
                {
                    "archive_id": row.id,
                    "suite_id": row.suite_id,
                    "suite_version": row.suite_version,
                    "epoch": row.epoch,
                    "cases": list(row.cases_json or []),
                    "reason": row.reason or "",
                    "archived_at": _iso(row.archived_at),
                }
                for row in rows
            ],
        }

    # -------------------- 经验卡单卡归因 --------------------

    def attribute_experiences(
        self,
        suite_id: int,
        *,
        reference_run_id: int | None = None,
        experience_ids: list[int] | None = None,
        target_experience_ids: list[int] | None = None,
        samples_per_case: int | None = None,
        use_llm: bool | None = None,
        max_cards: int | None = None,
        prune_threshold: float = 0.5,
        apply_prune: bool = False,
    ) -> dict[str, Any]:
        """对经验卡做 leave-one-out 消融，估计每条卡对回归分/维度的贡献。

        归因口径：ablation(去掉该卡) 相对 reference(整包) 的分数变化取负，
        即 contribution>0 表示该卡有正贡献；去掉后反而变好表示该卡有害。
        """
        suite = self.get_suite(suite_id)
        all_active = self.data.list_experiences(status="active", limit=500)
        active_by_id = {
            int(card.get("experience_id") or card.get("id") or 0): card
            for card in all_active
            if int(card.get("experience_id") or card.get("id") or 0) > 0
        }
        if experience_ids:
            base_ids = []
            for raw in experience_ids:
                value = int(raw or 0)
                if value > 0 and value in active_by_id and value not in base_ids:
                    base_ids.append(value)
        else:
            base_ids = sorted(active_by_id)
        if not base_ids:
            raise GameError(
                "NARRATIVE_ATTRIBUTION_NO_EXPERIENCES",
                "没有可归因的 active 经验卡",
                422,
            )
        cap = int(max_cards or settings.narrative_attribution_max_cards or 50)
        if target_experience_ids:
            target_ids = []
            for raw in target_experience_ids:
                value = int(raw or 0)
                if value in base_ids and value not in target_ids:
                    target_ids.append(value)
            if not target_ids:
                raise GameError(
                    "NARRATIVE_ATTRIBUTION_TARGET_INVALID",
                    "target_experience_ids 不在可归因的 active 基准集合中",
                    422,
                )
        else:
            target_ids = base_ids[: max(1, cap)]
        explicit_subset = bool(experience_ids)
        if reference_run_id is not None:
            reference = self.get_run(int(reference_run_id))
            if reference["suite_id"] != int(suite_id):
                raise GameError(
                    "NARRATIVE_ATTRIBUTION_REFERENCE_INVALID",
                    "参考运行不属于该回归集",
                    422,
                )
            if reference["status"] != "completed":
                raise GameError(
                    "NARRATIVE_ATTRIBUTION_REFERENCE_INVALID",
                    "参考运行尚未完成",
                    422,
                )
        else:
            queued = self.enqueue_run(
                suite_id,
                experience_mode="active",
                experience_ids=base_ids if explicit_subset else [],
                samples_per_case=samples_per_case,
                use_llm=use_llm,
                trigger="attribution",
            )
            reference = self.execute_run(queued["run_id"])
            if reference["status"] != "completed":
                raise GameError(
                    "NARRATIVE_ATTRIBUTION_REFERENCE_FAILED",
                    f"参考运行失败：{reference.get('last_error') or ''}",
                    500,
                )
        effective_samples = (
            int(samples_per_case)
            if samples_per_case is not None
            else int((reference.get("payload") or {}).get("samples_per_case") or 1)
        )
        items: list[dict[str, Any]] = []
        suggested_retire: list[int] = []
        pruned: list[dict[str, Any]] = []
        for experience_id in target_ids:
            card = active_by_id[experience_id]
            subset = [item for item in base_ids if item != experience_id]
            queued = self.enqueue_run(
                suite_id,
                baseline_run_id=int(reference["run_id"]),
                experience_mode="active" if subset else "none",
                experience_ids=subset,
                samples_per_case=effective_samples,
                use_llm=use_llm,
                trigger="attribution",
            )
            run = self.execute_run(queued["run_id"])
            status = "completed" if run["status"] == "completed" else "failed"
            result = run.get("result") or {}
            comparison = (
                result.get("comparison")
                if isinstance(result.get("comparison"), dict)
                else {}
            )
            overall = (
                comparison.get("overall")
                if isinstance(comparison.get("overall"), dict)
                else {}
            )
            delta_payload = (
                overall.get("delta") if isinstance(overall.get("delta"), dict) else {}
            )
            score_delta = delta_payload.get("score_delta")
            contribution = (
                round(-float(score_delta), 2)
                if isinstance(score_delta, (int, float))
                else None
            )
            decision = str(overall.get("decision") or result.get("decision") or "")
            item = {
                "experience_id": experience_id,
                "dimension": str(card.get("dimension") or ""),
                "constraint_text": str(card.get("constraint_text") or ""),
                "ablation_run_id": run.get("run_id"),
                "status": status,
                "decision": decision,
                "score_delta": score_delta,
                "contribution_score": contribution,
                "pass_rate_delta": delta_payload.get("pass_rate_delta"),
                "hard_failed_delta": delta_payload.get("hard_failed_delta"),
                "dimension_deltas": dict(delta_payload.get("dimension_deltas") or {}),
                "reasons": list(overall.get("reasons") or result.get("reasons") or []),
            }
            if (
                contribution is not None
                and contribution <= -abs(float(prune_threshold))
            ):
                suggested_retire.append(experience_id)
            now = utcnow()
            with db_session() as session:
                row = NarrativeExperienceAttribution(
                    suite_id=int(suite_id),
                    reference_run_id=int(reference["run_id"]),
                    experience_id=int(experience_id),
                    dimension=item["dimension"][:48],
                    ablation_run_id=item["ablation_run_id"],
                    status=status,
                    contribution_score=contribution,
                    score_delta=(
                        float(score_delta)
                        if isinstance(score_delta, (int, float))
                        else None
                    ),
                    pass_rate_delta=(
                        float(item["pass_rate_delta"])
                        if isinstance(item["pass_rate_delta"], (int, float))
                        else None
                    ),
                    hard_failed_delta=(
                        int(item["hard_failed_delta"])
                        if isinstance(item["hard_failed_delta"], (int, float))
                        else None
                    ),
                    decision=decision[:16],
                    report_json=item,
                    created_at=now,
                )
                session.add(row)
                session.flush()
                item["attribution_id"] = row.id
            items.append(item)
            if apply_prune and experience_id in suggested_retire:
                updated = self.data.update_experience_status(
                    experience_id,
                    "retired",
                    f"attribution prune: contribution={contribution}",
                )
                if isinstance(updated, dict) and not updated.get("error"):
                    pruned.append({"experience_id": experience_id, **updated})
        items.sort(
            key=lambda entry: (
                entry.get("contribution_score")
                if isinstance(entry.get("contribution_score"), (int, float))
                else 9999
            )
        )
        return {
            "schema_version": "narrative_experience_attribution.v1",
            "platform_schema_version": PLATFORM_SCHEMA_VERSION,
            "suite_id": int(suite_id),
            "suite_name": suite["name"],
            "reference_run_id": int(reference["run_id"]),
            "base_experience_ids": base_ids,
            "samples_per_case": effective_samples,
            "items": items,
            "suggested_retire_ids": suggested_retire,
            "prune_threshold": float(prune_threshold),
            "applied_prune": bool(apply_prune),
            "pruned": pruned,
        }

    def list_attributions(
        self, *, suite_id: int | None = None, limit: int = 100
    ) -> dict[str, Any]:
        with db_session() as session:
            query = select(NarrativeExperienceAttribution).order_by(
                NarrativeExperienceAttribution.id.desc()
            )
            if suite_id is not None:
                query = query.where(
                    NarrativeExperienceAttribution.suite_id == int(suite_id)
                )
            rows = list(
                session.scalars(query.limit(max(1, min(int(limit), 500)))).all()
            )
        return {
            "schema_version": "narrative_experience_attribution.v1",
            "items": [
                {
                    "attribution_id": row.id,
                    "suite_id": row.suite_id,
                    "reference_run_id": row.reference_run_id,
                    "experience_id": row.experience_id,
                    "dimension": row.dimension,
                    "ablation_run_id": row.ablation_run_id,
                    "status": row.status,
                    "contribution_score": row.contribution_score,
                    "score_delta": row.score_delta,
                    "pass_rate_delta": row.pass_rate_delta,
                    "hard_failed_delta": row.hard_failed_delta,
                    "decision": row.decision,
                    "report": dict(row.report_json or {}),
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ],
        }

    def _resolve_baseline(
        self,
        suite_id: int,
        payload: dict[str, Any],
        current_run_id: int,
    ) -> dict[str, Any] | None:
        explicit = payload.get("baseline_run_id")
        if explicit:
            try:
                candidate = self.get_run(int(explicit))
            except GameError:
                return None
            if candidate["status"] == "completed":
                return candidate
            return None
        with db_session() as session:
            row = session.scalar(
                select(NarrativeRegressionRun)
                .where(
                    NarrativeRegressionRun.suite_id == int(suite_id),
                    NarrativeRegressionRun.status == "completed",
                    NarrativeRegressionRun.id != int(current_run_id),
                )
                .order_by(NarrativeRegressionRun.id.desc())
                .limit(1)
            )
            if row is None:
                return None
            return self._run_dict(row)

    # -------------------- 序列化 --------------------

    @staticmethod
    def _suite_dict(row: NarrativeRegressionSuite) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "suite_id": row.id,
            "name": row.name,
            "description": row.description or "",
            "version": int(row.version or 1),
            "cases": list(row.cases_json or []),
            "case_count": len(row.cases_json or []),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    @staticmethod
    def _run_dict(row: NarrativeRegressionRun) -> dict[str, Any]:
        return {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "run_id": row.id,
            "suite_id": row.suite_id,
            "status": row.status,
            "trigger": row.trigger,
            "baseline_run_id": row.baseline_run_id,
            "experience_mode": row.experience_mode,
            "active_experience_fingerprint": row.active_experience_fingerprint or "",
            "payload": dict(row.payload_json or {}),
            "result": dict(row.result_json or {}),
            "last_error": row.last_error or "",
            "created_at": _iso(row.created_at),
            "started_at": _iso(row.started_at),
            "completed_at": _iso(row.completed_at),
            "updated_at": _iso(row.updated_at),
        }


class NarrativeRegressionWorker:
    """回归长跑 worker：周期创建到期运行并执行 pending 运行。"""

    def __init__(
        self,
        interval: float | None = None,
        service: NarrativeRegressionService | None = None,
    ) -> None:
        self.interval = float(
            interval or settings.narrative_regression_worker_interval or 30.0
        )
        self.service = service or NarrativeRegressionService()
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="narrative-regression-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 - 单轮异常不终止线程，错误落运行记录
                continue

    def run_once(self) -> dict[str, Any]:
        tick = self.service.scheduler_tick()
        pending = self.service.run_next_pending()
        return {"tick": tick, "run": pending}
