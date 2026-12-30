"""14.8C 基于 RAG 日志的召回调优：日志分析、候选重排 profile 与离线评测比较。

边界：
- 纯离线/确定性计算：基于已存储的脱敏日志（候选 ID/分数/来源/类型），
  不读取秘密原文、不重新调用模型/检索；
- profile 只影响候选重排/检索权重，默认 baseline 与既有检索行为一致；
- 调参结论只作为建议/门禁输入，不在线根据单条日志自动改默认配置。
"""

from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from app.domain.rag_log import SCHEMA_VERSION as RAG_LOG_SCHEMA_VERSION, evaluate_eval_set

SCHEMA_VERSION = "rag_tuning.v1"
BASELINE_PROFILE = "baseline"

# 数据驱动的检索调优 profile；字段与 RetrievalService 读取一致。
TUNING_PROFILES: dict[str, dict[str, Any]] = {
    "baseline": {
        "description": "既有默认检索权重",
        "keyword_weight": 1.0,
        "bm25_weight": 1.0,
        "phrase_bonus": 5.0,
        "single_char_min_matches": 2,
        "single_char_weight": 1.0,
        "event_type_weights": {},
        "source_weights": {},
        "recent_quota": None,
    },
    "narrative_clue_boost": {
        "description": "叙事/线索事件加权，降低行动回声与系统消息权重",
        "keyword_weight": 1.0,
        "bm25_weight": 1.0,
        "phrase_bonus": 6.0,
        "single_char_min_matches": 2,
        "single_char_weight": 1.0,
        "event_type_weights": {
            "narrative.completed": 1.25,
            "clue.discovered": 1.35,
            "npc.response": 1.15,
            "action.declared": 0.85,
            "system.message": 0.9,
            "check.resolved": 0.95,
        },
        "source_weights": {"keyword": 1.05, "bm25": 1.0, "vector": 1.0, "recent": 0.95, "single_char": 0.9},
        "recent_quota": None,
    },
    "reference_recent_focus": {
        "description": "回指类查询强化最近对话与叙事来源",
        "keyword_weight": 1.0,
        "bm25_weight": 1.0,
        "phrase_bonus": 5.0,
        "single_char_min_matches": 2,
        "single_char_weight": 1.0,
        "event_type_weights": {"narrative.completed": 1.15, "action.declared": 0.95},
        "source_weights": {"keyword": 1.0, "recent": 1.15, "vector": 1.0, "single_char": 0.95},
        "recent_quota": 3,
    },
}


def resolve_tuning_profile(name: Any) -> dict[str, Any]:
    """合并 baseline 与指定 profile；未知 name 回退 baseline（不改默认行为）。"""
    base = copy.deepcopy(TUNING_PROFILES[BASELINE_PROFILE])
    requested = str(name or BASELINE_PROFILE).strip() or BASELINE_PROFILE
    extra = TUNING_PROFILES.get(requested)
    if extra is None:
        requested = BASELINE_PROFILE
        extra = TUNING_PROFILES[BASELINE_PROFILE]
    merged = copy.deepcopy(base)
    for key, value in extra.items():
        if key in {"event_type_weights", "source_weights"} and isinstance(value, dict):
            target = dict(merged.get(key) or {})
            target.update({str(k): float(v) for k, v in value.items()})
            merged[key] = target
        elif key == "description":
            merged[key] = str(value or "")
        else:
            merged[key] = value
    merged["name"] = requested
    return merged


def apply_profile_to_candidates(
    candidates: list[dict[str, Any]] | None,
    profile: str | dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """按 profile 对已存候选做确定性重排（只动分数/排名，不新增字段内容）。"""
    tuning = (
        resolve_tuning_profile(profile)
        if not isinstance(profile, dict)
        else profile
    )
    event_weights = {
        str(key): float(value)
        for key, value in (tuning.get("event_type_weights") or {}).items()
    }
    source_weights = {
        str(key): float(value)
        for key, value in (tuning.get("source_weights") or {}).items()
    }
    reranked: list[dict[str, Any]] = []
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        raw_score = float(item.get("score") or 0.0)
        source = str(item.get("source") or "unknown")
        event_type = str(item.get("type") or "")
        adjusted = (
            raw_score
            * float(source_weights.get(source, 1.0))
            * float(event_weights.get(event_type, 1.0))
        )
        updated = {
            **item,
            "score": round(adjusted, 4),
            "original_score": round(raw_score, 4),
        }
        reranked.append(updated)
    reranked.sort(
        key=lambda item: (
            float(item.get("score") or 0.0),
            int(item.get("seq") or 0),
        ),
        reverse=True,
    )
    for rank, item in enumerate(reranked, start=1):
        item["rank"] = rank
    return reranked


def _payload_of(log: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(log, dict):
        return {}
    payload = log.get("payload")
    return payload if isinstance(payload, dict) else log


def analyze_logs(
    logs: list[dict[str, Any]] | None, *, limit: int = 20
) -> dict[str, Any]:
    """从脱敏日志分析低召回/未注入/未使用与来源分布，输出可重复统计。"""
    rows = [log for log in (logs or []) if isinstance(log, dict)]
    total = len(rows)
    zero_hit = 0
    zero_injected = 0
    zero_used = 0
    dedupe_saturated = 0
    reference_total = 0
    reference_low_recall = 0
    by_phase: dict[str, dict[str, int]] = {}
    by_scope: dict[str, dict[str, int]] = {}
    by_source: Counter[str] = Counter()
    by_event_type: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    low_queries: list[dict[str, Any]] = []
    for log in rows:
        payload = _payload_of(log)
        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        candidates = len(payload.get("candidates") or [])
        injected = len((payload.get("injection") or {}).get("seqs") or [])
        deduped = int(
            (payload.get("dedupe") or {}).get("count")
            or counts.get("deduped")
            or 0
        )
        used = len((payload.get("usage") or {}).get("used_seqs") or [])
        is_reference = bool(
            (payload.get("reference") or {}).get("is_reference")
            or log.get("is_reference")
        )
        phase = str(payload.get("phase") or log.get("phase") or "unknown")
        scope = str(payload.get("scope") or log.get("scope") or "unknown")
        if candidates == 0:
            zero_hit += 1
        if injected == 0:
            zero_injected += 1
        if injected > 0 and used == 0:
            zero_used += 1
        if candidates > 0 and injected == 0 and deduped > 0:
            dedupe_saturated += 1
        if is_reference:
            reference_total += 1
            if candidates == 0 or injected == 0:
                reference_low_recall += 1
        reason = ""
        if candidates == 0:
            reason = "hit_miss"
        elif injected == 0 and deduped > 0:
            reason = "dedupe_saturated"
        elif injected == 0:
            reason = "injected_zero"
        elif used == 0:
            reason = "used_zero"
        if reason:
            reason_counts[reason] += 1
            if len(low_queries) < max(1, int(limit or 20)):
                low_queries.append(
                    {
                        "log_id": log.get("id", payload.get("id")),
                        "room_id": payload.get("room_id") or log.get("room_id"),
                        "phase": phase,
                        "scope": scope,
                        "is_reference": is_reference,
                        "query": str(
                            payload.get("query_normalized")
                            or payload.get("query")
                            or ""
                        )[:200],
                        "query_hash": str(payload.get("query_hash") or ""),
                        "candidate_count": candidates,
                        "deduped_count": deduped,
                        "injected_count": injected,
                        "used_count": used,
                        "reason": reason,
                    }
                )
        for bucket_map, key in ((by_phase, phase), (by_scope, scope)):
            bucket = bucket_map.setdefault(
                key,
                {"total": 0, "hit": 0, "injected": 0, "used": 0, "zero_hit": 0},
            )
            bucket["total"] += 1
            if candidates > 0:
                bucket["hit"] += 1
            if injected > 0:
                bucket["injected"] += 1
            if used > 0:
                bucket["used"] += 1
            if candidates == 0:
                bucket["zero_hit"] += 1
        for item in payload.get("candidates") or []:
            if not isinstance(item, dict):
                continue
            by_source[str(item.get("source") or "unknown")] += 1
            by_event_type[str(item.get("type") or "unknown")] += 1
    return {
        "schema_version": SCHEMA_VERSION,
        "rag_log_schema_version": RAG_LOG_SCHEMA_VERSION,
        "total": total,
        "hit_zero_count": zero_hit,
        "injected_zero_count": zero_injected,
        "used_zero_count": zero_used,
        "dedupe_saturated_count": dedupe_saturated,
        "hit_zero_rate": round(zero_hit / total, 3) if total else 0.0,
        "injected_zero_rate": round(zero_injected / total, 3) if total else 0.0,
        "used_zero_rate": round(zero_used / total, 3) if total else 0.0,
        "reference": {
            "total": reference_total,
            "low_recall": reference_low_recall,
            "low_recall_rate": (
                round(reference_low_recall / reference_total, 3)
                if reference_total
                else 0.0
            ),
        },
        "reasons": dict(sorted(reason_counts.items())),
        "by_phase": by_phase,
        "by_scope": by_scope,
        "by_source": dict(sorted(by_source.items())),
        "by_event_type": dict(sorted(by_event_type.items())),
        "low_recall_queries": low_queries,
    }


def _reranked_logs_for_profile(
    logs: list[dict[str, Any]], profile: dict[str, Any]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for log in logs:
        payload = copy.deepcopy(_payload_of(log))
        payload["candidates"] = apply_profile_to_candidates(
            payload.get("candidates") or [], profile
        )
        payload["counts"] = {
            **(payload.get("counts") or {}),
            "candidates": len(payload["candidates"]),
        }
        result.append(
            {
                "id": log.get("id", payload.get("id")),
                "payload": payload,
            }
        )
    return result


def compare_profiles(
    logs: list[dict[str, Any]] | None,
    eval_set: dict[str, Any] | None,
    profiles: list[str] | None = None,
    *,
    default_top_k: int = 10,
) -> dict[str, Any]:
    """在同一批日志与标注评测集上比较多个 profile 的 Recall@K/Precision/MRR。"""
    log_rows = [log for log in (logs or []) if isinstance(log, dict)]
    names = list(
        dict.fromkeys(
            [BASELINE_PROFILE]
            + [
                str(name)
                for name in (profiles or TUNING_PROFILES.keys())
                if str(name) in TUNING_PROFILES
            ]
        )
    )
    results: list[dict[str, Any]] = []
    baseline_metrics: dict[str, Any] | None = None
    for name in names:
        tuning = resolve_tuning_profile(name)
        synthetic = _reranked_logs_for_profile(log_rows, tuning)
        evaluation = evaluate_eval_set(
            eval_set, synthetic, default_top_k=default_top_k
        )
        metrics = evaluation.get("metrics") or {}
        entry = {
            "name": name,
            "description": str(tuning.get("description") or ""),
            "tuning": {
                key: value
                for key, value in tuning.items()
                if key not in {"description", "name"}
            },
            "cases_total": int(evaluation.get("cases_total") or 0),
            "labeled": int(evaluation.get("labeled") or 0),
            "unlabeled": int(evaluation.get("unlabeled") or 0),
            "matched_logs": int(evaluation.get("matched_logs") or 0),
            "metrics": metrics,
        }
        if name == BASELINE_PROFILE:
            baseline_metrics = metrics
        results.append(entry)
    metric_keys = ("recall_at_k", "precision_at_k", "mrr")
    evaluated = [item for item in results if item["labeled"] > 0]
    has_labeled = bool(evaluated)
    gate_ok = False
    recommended = BASELINE_PROFILE
    for item in results:
        if item["name"] == BASELINE_PROFILE:
            item["deltas"] = {key: 0.0 for key in metric_keys}
            item["no_regression"] = True
            item["improved"] = False
            continue
        deltas: dict[str, float | None] = {}
        no_regression = True
        improved = False
        for key in metric_keys:
            current = item["metrics"].get(key)
            baseline = (baseline_metrics or {}).get(key)
            if current is None or baseline is None:
                deltas[key] = None
                continue
            delta = round(float(current) - float(baseline), 3)
            deltas[key] = delta
            if delta < 0:
                no_regression = False
            if delta > 0:
                improved = True
        item["deltas"] = deltas
        item["no_regression"] = no_regression
        item["improved"] = improved
    if has_labeled:
        eligible = [
            item
            for item in results
            if item["name"] != BASELINE_PROFILE
            and item.get("no_regression")
            and item.get("improved")
        ]
        if eligible:
            eligible.sort(
                key=lambda item: (
                    float(item["metrics"].get("recall_at_k") or 0),
                    float(item["metrics"].get("mrr") or 0),
                    float(item["metrics"].get("precision_at_k") or 0),
                    item["name"],
                ),
                reverse=True,
            )
            recommended = str(eligible[0]["name"])
            gate_ok = True
    return {
        "schema_version": SCHEMA_VERSION,
        "profiles": [
            {
                "name": item["name"],
                "description": item["description"],
                "tuning": item["tuning"],
                "metrics": item["metrics"],
                "deltas": item.get("deltas") or {},
                "no_regression": bool(item.get("no_regression")),
                "improved": bool(item.get("improved")),
                "matched_logs": item["matched_logs"],
                "labeled": item["labeled"],
                "unlabeled": item["unlabeled"],
                "cases_total": item["cases_total"],
            }
            for item in results
        ],
        "labeled": bool(has_labeled),
        "gate_ok": gate_ok,
        "recommended_profile": recommended,
        "baseline_profile": BASELINE_PROFILE,
        "default_profile_unchanged": True,
    }
