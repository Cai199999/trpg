"""P2-2 LLMOps 纯领域规则：数据集/基线摘要、rubric 校准与隔离、canary 回滚、额度排队。

原则：
- 所有阈值由调用方（配置/策略）传入，本模块不做散落硬编码的业务判断；
- 只做确定性计算与契约校验，不访问数据库、不发网络请求；
- 失败关闭（fail-closed）：校准/隔离样本不足或违规时明确不通过并给出原因。
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

SCHEMA_VERSION = "llmops.v1"
DATASET_SCHEMA_VERSION = "eval_dataset.v1"
BASELINE_VERSION_SCHEMA = "eval_baseline_version.v1"
RUBRIC_CALIBRATION_SCHEMA = "rubric_calibration.v1"
CANARY_SCHEMA = "online_canary.v1"
EVAL_JOB_SCHEMA = "eval_job.v1"
THRESHOLD_REVIEW_SCHEMA = "threshold_review.v1"

CANARY_RUNNING = "running"
CANARY_ROLLED_BACK = "rolled_back"
CANARY_PROMOTED = "promoted"
CANARY_STOPPED = "stopped"
CANARY_STATUSES = (
    CANARY_RUNNING,
    CANARY_ROLLED_BACK,
    CANARY_PROMOTED,
    CANARY_STOPPED,
)

EVAL_JOB_QUEUED = "queued"
EVAL_JOB_WAITING_QUOTA = "waiting_quota"
EVAL_JOB_PROCESSING = "processing"
EVAL_JOB_DONE = "done"
EVAL_JOB_FAILED = "failed"
EVAL_JOB_CANCELLED = "cancelled"


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def dataset_digest(items: list[dict[str, Any]]) -> str:
    """数据集内容摘要：与条目顺序无关，仅由规范化内容决定（可重复）。"""
    normalized = sorted(
        (canonical_json(item) for item in items if isinstance(item, dict)),
    )
    return hashlib.sha256("\n".join(normalized).encode("utf-8")).hexdigest()


def baseline_digest(payload: dict[str, Any]) -> str:
    """基线版本摘要：排除生成时间等易变元数据，仅对模型/指标/门槛/样本求摘要。"""
    stable_keys = (
        "model",
        "provider",
        "mock",
        "rooms_completed",
        "samples",
        "summary",
        "hard_flywheel",
        "details",
        "reasoning_effort",
        "tier",
        "kind",
    )
    projected = {
        key: payload.get(key)
        for key in stable_keys
        if key in payload
    }
    if not projected:
        projected = {
            key: value
            for key, value in payload.items()
            if key not in {"generated_at", "output", "note"}
        }
    return hashlib.sha256(canonical_json(projected).encode("utf-8")).hexdigest()


def next_version_name(versions: list[str], prefix: str = "v") -> str:
    """生成下一个递增版本号（v1/v2/...）；忽略非标准版本名。"""
    numbers: list[int] = []
    for item in versions:
        text = str(item or "").strip()
        if not text.startswith(prefix):
            continue
        raw = text[len(prefix) :]
        if raw.isdigit():
            numbers.append(int(raw))
    return f"{prefix}{max(numbers, default=0) + 1}"


def _score_pairs(
    samples: list[dict[str, Any]], dimension: str
) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        human = (
            sample.get("human_scores")
            if isinstance(sample.get("human_scores"), dict)
            else {}
        )
        evaluator = (
            sample.get("evaluator_scores")
            if isinstance(sample.get("evaluator_scores"), dict)
            else {}
        )
        left = human.get(dimension)
        right = evaluator.get(dimension)
        if isinstance(left, bool) or isinstance(right, bool):
            continue
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            pairs.append((float(left), float(right)))
    return pairs


def evaluate_rubric_calibration(
    samples: list[dict[str, Any]],
    *,
    dimensions: list[str],
    min_samples: int,
    min_agreement: float,
    max_mae: float,
    min_winner_agreement: float = 0.6,
) -> dict[str, Any]:
    """rubric evaluator 与人类标注一致性校准（失败关闭）。

    - 逐维统计样本数、MAE、完全一致率、±1 容忍一致率；
    - 若有 winner 标注，统计配对裁定一致率；
    - 任一维度样本不足或任一阈值不达标即 passed=false。
    """
    dims = [str(item) for item in dimensions if str(item or "").strip()]
    per_dimension: dict[str, dict[str, Any]] = {}
    reasons: list[str] = []
    agreements: list[float] = []
    maes: list[float] = []
    total_pairs = 0
    insufficient_dimensions: list[str] = []
    for dimension in dims:
        pairs = _score_pairs(samples, dimension)
        count = len(pairs)
        total_pairs += count
        if count == 0:
            per_dimension[dimension] = {
                "samples": 0,
                "mae": None,
                "exact_agreement": None,
                "within_one_agreement": None,
                "insufficient": True,
            }
            insufficient_dimensions.append(dimension)
            continue
        diffs = [abs(left - right) for left, right in pairs]
        exact = sum(1 for diff in diffs if diff <= 1e-9) / count
        within_one = sum(1 for diff in diffs if diff <= 1.0 + 1e-9) / count
        mae = sum(diffs) / count
        insufficient = count < max(1, int(min_samples))
        if insufficient:
            insufficient_dimensions.append(dimension)
        per_dimension[dimension] = {
            "samples": count,
            "mae": round(mae, 4),
            "exact_agreement": round(exact, 4),
            "within_one_agreement": round(within_one, 4),
            "insufficient": insufficient,
        }
        agreements.append(within_one)
        maes.append(mae)
    if not dims:
        reasons.append("rubric_dimensions_empty")
    if insufficient_dimensions:
        reasons.append(
            f"insufficient_samples:{','.join(insufficient_dimensions)}"
        )
    winner_pairs = 0
    winner_matches = 0
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        human_winner = str(sample.get("human_winner") or "").strip().upper()
        evaluator_winner = str(
            sample.get("evaluator_winner") or ""
        ).strip().upper()
        if human_winner and evaluator_winner:
            winner_pairs += 1
            if human_winner == evaluator_winner:
                winner_matches += 1
    winner_agreement = (
        round(winner_matches / winner_pairs, 4) if winner_pairs else None
    )
    if winner_pairs:
        if winner_pairs < max(1, int(min_samples)):
            reasons.append(f"insufficient_winner_samples:{winner_pairs}")
        elif winner_agreement is not None and winner_agreement < float(
            min_winner_agreement
        ):
            reasons.append(
                f"winner_agreement_below_threshold:{winner_agreement}<"
                f"{round(float(min_winner_agreement), 4)}"
            )
    mean_agreement = (
        round(sum(agreements) / len(agreements), 4) if agreements else None
    )
    mean_mae = round(sum(maes) / len(maes), 4) if maes else None
    if (
        mean_agreement is not None
        and mean_agreement < float(min_agreement)
    ):
        reasons.append(
            f"agreement_below_threshold:{mean_agreement}<"
            f"{round(float(min_agreement), 4)}"
        )
    if mean_mae is not None and mean_mae > float(max_mae) + 1e-9:
        reasons.append(
            f"mae_above_threshold:{mean_mae}>{round(float(max_mae), 4)}"
        )
    passed = bool(
        dims
        and not reasons
        and mean_agreement is not None
        and mean_mae is not None
    )
    return {
        "schema_version": RUBRIC_CALIBRATION_SCHEMA,
        "dimensions": dims,
        "sample_count": len([item for item in samples if isinstance(item, dict)]),
        "scored_pairs": total_pairs,
        "agreement_rate": mean_agreement,
        "mae": mean_mae,
        "winner_pairs": winner_pairs,
        "winner_agreement": winner_agreement,
        "within_one_rate": mean_agreement,
        "exact_agreement_rate": (
            round(
                sum(
                    (item.get("exact_agreement") or 0.0)
                    for item in per_dimension.values()
                    if isinstance(item, dict)
                )
                / max(
                    1,
                    len(
                        [
                            item
                            for item in per_dimension.values()
                            if isinstance(item, dict)
                            and item.get("exact_agreement") is not None
                        ]
                    ),
                ),
                4,
            )
            if any(
                item.get("exact_agreement") is not None
                for item in per_dimension.values()
                if isinstance(item, dict)
            )
            else None
        ),
        "per_dimension": per_dimension,
        "thresholds": {
            "min_samples": int(min_samples),
            "min_agreement": float(min_agreement),
            "max_mae": float(max_mae),
            "min_winner_agreement": float(min_winner_agreement),
        },
        "passed": passed,
        "reasons": reasons,
    }


def evaluate_calibration_isolation(
    *,
    evaluator_model: str,
    generator_model: str = "",
    blind: bool = True,
    visible_only: bool = True,
    calibration_sample_ids: list[str] | None = None,
    runtime_sample_ids: list[str] | None = None,
    require_distinct_model: bool = False,
) -> dict[str, Any]:
    """rubric evaluator 隔离校验：盲评、只读玩家可见内容、校准集与运行集不相交。"""
    violations: list[str] = []
    warnings: list[str] = []
    evaluator = str(evaluator_model or "").strip().lower()
    generator = str(generator_model or "").strip().lower()
    if not evaluator:
        violations.append("evaluator_model_missing")
    if not blind:
        violations.append("evaluator_not_blind")
    if not visible_only:
        violations.append("evaluator_not_visible_only")
    if evaluator and generator and evaluator == generator:
        message = "evaluator_same_model_as_generator"
        if require_distinct_model:
            violations.append(message)
        else:
            warnings.append(message)
    calibration_ids = {
        str(item).strip()
        for item in (calibration_sample_ids or [])
        if str(item or "").strip()
    }
    runtime_ids = {
        str(item).strip()
        for item in (runtime_sample_ids or [])
        if str(item or "").strip()
    }
    overlap = sorted(calibration_ids & runtime_ids)
    if overlap:
        violations.append(f"calibration_runtime_overlap:{','.join(overlap)}")
    return {
        "ok": not violations,
        "violations": violations,
        "warnings": warnings,
        "evaluator_model": str(evaluator_model or "").strip(),
        "generator_model": str(generator_model or "").strip(),
        "blind": bool(blind),
        "visible_only": bool(visible_only),
        "calibration_sample_count": len(calibration_ids),
        "runtime_sample_count": len(runtime_ids),
        "overlap_count": len(overlap),
    }


def canary_bucket(experiment_id: str, unit_id: int | str) -> float:
    """稳定分桶：同一实验+单元永远落在同一百分位 [0, 100)。"""
    seed = f"{str(experiment_id or '').strip()}:{str(unit_id)}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 10000 / 100.0


def assign_canary_variant(
    *,
    experiment_id: str,
    unit_id: int | str,
    traffic_percent: float,
    status: str = CANARY_RUNNING,
    baseline_label: str = "baseline",
    candidate_label: str = "candidate",
) -> dict[str, Any]:
    bucket = canary_bucket(experiment_id, unit_id)
    status_value = str(status or CANARY_RUNNING)
    traffic = max(0.0, min(100.0, float(traffic_percent or 0.0)))
    if status_value == CANARY_PROMOTED:
        variant = candidate_label
    elif status_value == CANARY_RUNNING and bucket < traffic:
        variant = candidate_label
    else:
        variant = baseline_label
    return {
        "schema_version": CANARY_SCHEMA,
        "experiment_id": str(experiment_id or ""),
        "unit_id": unit_id,
        "bucket": bucket,
        "traffic_percent": traffic,
        "status": status_value,
        "variant": variant,
        "in_canary": variant == candidate_label,
    }


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _canary_variant_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scores: list[float] = []
    tokens: list[float] = []
    costs: list[float] = []
    passed = 0
    passed_total = 0
    hard_failed = 0
    errors = 0
    for row in rows:
        if isinstance(row.get("score"), (int, float)) and not isinstance(
            row.get("score"), bool
        ):
            scores.append(float(row["score"]))
        if "passed" in row and row.get("passed") is not None:
            passed_total += 1
            if bool(row.get("passed")):
                passed += 1
        if bool(row.get("hard_failed")):
            hard_failed += 1
        if bool(row.get("error")):
            errors += 1
        if isinstance(row.get("tokens"), (int, float)):
            tokens.append(float(row["tokens"]))
        if isinstance(row.get("cost_usd"), (int, float)):
            costs.append(float(row["cost_usd"]))
    count = len(rows)
    return {
        "samples": count,
        "mean_score": _mean(scores),
        "score_samples": len(scores),
        "pass_rate": round(passed / passed_total, 4) if passed_total else None,
        "pass_total": passed_total,
        "hard_fail_rate": round(hard_failed / count, 4) if count else None,
        "error_rate": round(errors / count, 4) if count else None,
        "mean_tokens": _mean(tokens),
        "mean_cost_usd": _mean(costs),
    }


def evaluate_canary_rollback(
    observations: list[dict[str, Any]],
    *,
    baseline_label: str = "baseline",
    candidate_label: str = "candidate",
    min_samples_per_variant: int,
    max_score_drop: float,
    max_pass_rate_drop: float,
    max_hard_fail_rate_increase: float,
    max_error_rate_increase: float,
) -> dict[str, Any]:
    """在线 canary 自动回滚判定：候选相对基线任一关键指标越界即回滚。"""
    baseline_rows = [
        row
        for row in observations
        if isinstance(row, dict)
        and str(row.get("variant") or "") == baseline_label
    ]
    candidate_rows = [
        row
        for row in observations
        if isinstance(row, dict)
        and str(row.get("variant") or "") == candidate_label
    ]
    baseline = _canary_variant_metrics(baseline_rows)
    candidate = _canary_variant_metrics(candidate_rows)
    breaches: list[str] = []
    min_samples = max(1, int(min_samples_per_variant))
    insufficient = (
        baseline["samples"] < min_samples
        or candidate["samples"] < min_samples
    )
    if not insufficient:
        if (
            baseline["mean_score"] is not None
            and candidate["mean_score"] is not None
            and candidate["mean_score"]
            < baseline["mean_score"] - float(max_score_drop)
        ):
            breaches.append(
                f"score_drop:{candidate['mean_score']}<"
                f"{round(baseline['mean_score'] - float(max_score_drop), 4)}"
            )
        if (
            baseline["pass_rate"] is not None
            and candidate["pass_rate"] is not None
            and candidate["pass_rate"]
            < baseline["pass_rate"] - float(max_pass_rate_drop)
        ):
            breaches.append(
                f"pass_rate_drop:{candidate['pass_rate']}<"
                f"{round(baseline['pass_rate'] - float(max_pass_rate_drop), 4)}"
            )
        for key, limit in (
            ("hard_fail_rate", float(max_hard_fail_rate_increase)),
            ("error_rate", float(max_error_rate_increase)),
        ):
            left = baseline.get(key)
            right = candidate.get(key)
            if left is not None and right is not None and right > left + limit:
                breaches.append(f"{key}_increase:{right}>{round(left + limit, 4)}")
    action = "rollback" if breaches else "keep"
    reasons = list(breaches)
    if insufficient:
        reasons.append(
            f"insufficient_samples:baseline={baseline['samples']},"
            f"candidate={candidate['samples']},min={min_samples}"
        )
    return {
        "schema_version": CANARY_SCHEMA,
        "action": action,
        "rollback": action == "rollback",
        "breaches": breaches,
        "reasons": reasons,
        "insufficient_samples": insufficient,
        "baseline": baseline,
        "candidate": candidate,
        "thresholds": {
            "min_samples_per_variant": min_samples,
            "max_score_drop": float(max_score_drop),
            "max_pass_rate_drop": float(max_pass_rate_drop),
            "max_hard_fail_rate_increase": float(max_hard_fail_rate_increase),
            "max_error_rate_increase": float(max_error_rate_increase),
        },
    }


def evaluate_eval_quota(
    *,
    spent_tokens: int = 0,
    spent_cost_usd: float = 0.0,
    quota_tokens: int = 0,
    quota_cost_usd: float = 0.0,
) -> dict[str, Any]:
    """评测任务额度检查：额度为 0 表示不限额；超限则排队等待而非失败。"""
    reasons: list[str] = []
    if int(quota_tokens or 0) > 0 and int(spent_tokens or 0) >= int(quota_tokens):
        reasons.append(f"quota_tokens_exceeded:{int(spent_tokens)}>={int(quota_tokens)}")
    if float(quota_cost_usd or 0.0) > 0 and float(spent_cost_usd or 0.0) >= float(
        quota_cost_usd
    ):
        reasons.append(
            f"quota_cost_exceeded:{round(float(spent_cost_usd), 6)}>="
            f"{round(float(quota_cost_usd), 6)}"
        )
    return {
        "allowed": not reasons,
        "reasons": reasons,
        "spent_tokens": int(spent_tokens or 0),
        "spent_cost_usd": round(float(spent_cost_usd or 0.0), 6),
        "quota_tokens": int(quota_tokens or 0),
        "quota_cost_usd": float(quota_cost_usd or 0.0),
    }


def build_threshold_changes(calibration_report: dict[str, Any]) -> list[dict[str, Any]]:
    """从校准报告提取需要人工复核/应用的阈值变更建议。"""
    changes: list[dict[str, Any]] = []
    for baseline in calibration_report.get("baselines") or []:
        if not isinstance(baseline, dict):
            continue
        name = str(baseline.get("name") or "")
        thresholds = baseline.get("thresholds")
        if not isinstance(thresholds, dict):
            continue
        for key, entry in thresholds.items():
            if not isinstance(entry, dict):
                continue
            if not entry.get("review_recommended"):
                continue
            changes.append(
                {
                    "baseline": name,
                    "metric": str(entry.get("metric") or ""),
                    "threshold_key": str(key or ""),
                    "current_threshold": entry.get("current_threshold"),
                    "suggested_threshold": entry.get("suggested_threshold"),
                    "basis": str(entry.get("basis") or ""),
                    "sample_count": entry.get("sample_count"),
                    "std": entry.get("std"),
                }
            )
    return changes


def apply_threshold_changes(
    changes: list[dict[str, Any]],
    *,
    approve: bool,
    note: str = "",
    reviewer: str = "",
) -> dict[str, Any]:
    """生成阈值复核结论：仅显式 approve=True 时应用，否则保持当前阈值。"""
    normalized = [
        dict(item) for item in changes if isinstance(item, dict)
    ]
    decision = "applied" if approve and normalized else (
        "kept" if normalized else "no_changes"
    )
    return {
        "schema_version": THRESHOLD_REVIEW_SCHEMA,
        "decision": decision,
        "applied": decision == "applied",
        "changes": normalized,
        "change_count": len(normalized),
        "note": str(note or ""),
        "reviewer": str(reviewer or ""),
    }


def safe_ratio(numerator: Any, denominator: Any) -> float | None:
    try:
        top = float(numerator)
        bottom = float(denominator)
    except (TypeError, ValueError):
        return None
    if bottom == 0 or math.isnan(top) or math.isnan(bottom):
        return None
    return round(top / bottom, 4)


# ---------------- 首字输出速度（first token latency）指标 ----------------


def percentile_value(values: list[float], fraction: float) -> float | None:
    """最近秩（nearest-rank）百分位；空列表返回 None。"""
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    ratio = max(0.0, min(1.0, float(fraction)))
    rank = max(1, int(math.ceil(ratio * len(ordered)))) - 1
    return round(ordered[max(0, min(len(ordered) - 1, rank))], 1)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        return None
    return round(number, 1)


def _first_token_timing_from_sample(
    payload: dict[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """从单条回合快照/载荷中提取 phase_timings_ms（仅 action 回合）。"""
    data = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
    if not isinstance(data, dict):
        return None, ""
    entry_kind = str(data.get("entry_kind") or "").strip()
    if entry_kind and entry_kind != "action":
        return None, ""
    extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
    timings = extra.get("phase_timings_ms")
    if not isinstance(timings, dict):
        timings = data.get("phase_timings_ms")
    if not isinstance(timings, dict):
        return None, entry_kind
    return timings, entry_kind


def summarize_first_token_timings(
    timings: list[dict[str, Any]],
    *,
    target_ms: float | int | None = None,
) -> dict[str, Any]:
    """首字输出速度指标：玩家视角 first_token_ms 与叙事阶段 narrate 首字分开统计。

    - ``first_token_ms``：回合开始 → 玩家看到首段叙事文本（含 plan/工具等待）；
    - ``narrate_first_token_ms``：叙事模型请求开始 → 首个 narration 增量；
    - 记录 stream / buffered / fallback 模式，流式回退不会伪装成流式样本。
    """
    first_values: list[float] = []
    narrate_values: list[float] = []
    plan_values: list[float] = []
    narrate_total_values: list[float] = []
    modes: dict[str, int] = {}
    for timing in timings or []:
        if not isinstance(timing, dict):
            continue
        first = _number(timing.get("first_token_ms"))
        if first is None:
            continue
        narrate_first = _number(timing.get("narrate_first_token_ms"))
        plan_ms = _number(timing.get("plan_ms"))
        narrate_ms = _number(timing.get("narrate_ms"))
        mode = str(timing.get("first_token_mode") or "buffered").strip() or "buffered"
        modes[mode] = modes.get(mode, 0) + 1
        first_values.append(max(0.0, first))
        if narrate_first is not None:
            narrate_values.append(max(0.0, narrate_first))
        if plan_ms is not None:
            plan_values.append(max(0.0, plan_ms))
        if narrate_ms is not None:
            narrate_total_values.append(max(0.0, narrate_ms))
    samples = len(first_values)
    streamed = int(modes.get("stream", 0))
    buffered = samples - streamed
    target = _number(target_ms)
    within_target = (
        sum(1 for value in first_values if value <= float(target))
        if target is not None and target > 0
        else None
    )
    return {
        "schema_version": "first_token_metrics.v1",
        "samples": samples,
        "avg_ms": round(sum(first_values) / samples, 1) if samples else None,
        "p50_ms": percentile_value(first_values, 0.5),
        "p95_ms": percentile_value(first_values, 0.95),
        "max_ms": round(max(first_values), 1) if first_values else None,
        "min_ms": round(min(first_values), 1) if first_values else None,
        "narrate_first_token_ms_avg": (
            round(sum(narrate_values) / len(narrate_values), 1)
            if narrate_values
            else None
        ),
        "narrate_first_token_ms_p95": percentile_value(narrate_values, 0.95),
        "plan_ms_avg": (
            round(sum(plan_values) / len(plan_values), 1) if plan_values else None
        ),
        "narrate_ms_avg": (
            round(sum(narrate_total_values) / len(narrate_total_values), 1)
            if narrate_total_values
            else None
        ),
        "streamed_turns": streamed,
        "buffered_turns": buffered,
        "streamed_rate": round(streamed / samples, 3) if samples else None,
        "modes": dict(sorted(modes.items())),
        "target_ms": target,
        "within_target_turns": within_target,
        "within_target_rate": (
            round(within_target / samples, 3)
            if within_target is not None and samples
            else None
        ),
    }


def first_token_timings_from_snapshots(
    snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    timings: list[dict[str, Any]] = []
    for item in snapshots or []:
        timing, _kind = _first_token_timing_from_sample(item)
        if timing is not None:
            timings.append(timing)
    return timings
