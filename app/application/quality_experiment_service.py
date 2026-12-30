"""质量 A/B 实验：稳定分桶与两版本评测集合对比。

- 只做分配与比较，不自动改提示词或模型；
- 复用叙事质量中台的评测集合对比与回归决策；
- 结论为 A/B/tie 与 promote/reject/rollback 建议，供人工或上层调优使用。
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.application.narrative_experience_service import NarrativeExperienceService
from app.config import settings

SCHEMA_VERSION = "quality_ab_experiment.v1"


def assign_variant(
    experiment_id: str, room_id: int | str, variants: tuple[str, ...] = ("A", "B")
) -> dict[str, Any]:
    options = [str(item) for item in variants if str(item)] or ["A", "B"]
    seed = f"{str(experiment_id or '').strip()}:{int(room_id or 0)}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    variant = options[int(digest[:8], 16) % len(options)]
    return {
        "schema_version": SCHEMA_VERSION,
        "experiment_id": str(experiment_id or ""),
        "room_id": int(room_id or 0),
        "variant": variant,
        "variants": options,
        "strategy": "stable_hash",
    }


def compare_variants(
    experiment_id: str,
    variant_a_evaluation_ids: list[int],
    variant_b_evaluation_ids: list[int],
    *,
    experience_service: NarrativeExperienceService | None = None,
) -> dict[str, Any]:
    service = experience_service or NarrativeExperienceService()
    comparison = service.compare_evaluation_sets(
        variant_a_evaluation_ids, variant_b_evaluation_ids
    )
    min_samples = max(
        1,
        int(
            getattr(settings, "quality_ab_min_samples_per_variant", 4) or 4
        ),
    )
    variant_a = comparison.get("baseline") or {}
    variant_b = comparison.get("candidate") or {}
    sample_a = int(variant_a.get("samples") or 0)
    sample_b = int(variant_b.get("samples") or 0)
    sample_sufficient = sample_a >= min_samples and sample_b >= min_samples
    delta = comparison.get("delta") or {}
    score_delta = delta.get("score_delta")
    decision = str(comparison.get("decision") or "")
    if isinstance(score_delta, (int, float)):
        if score_delta > 0:
            winner = "B"
        elif score_delta < 0:
            winner = "A"
        else:
            pass_delta = delta.get("pass_rate_delta")
            if isinstance(pass_delta, (int, float)) and pass_delta != 0:
                winner = "B" if pass_delta > 0 else "A"
            else:
                winner = "tie"
    else:
        winner = "tie"
    if not sample_sufficient:
        return {
            "schema_version": SCHEMA_VERSION,
            "experiment_id": str(experiment_id or ""),
            "assignment": {"strategy": "stable_hash", "variants": ["A", "B"]},
            "variant_a": variant_a,
            "variant_b": variant_b,
            "delta": delta,
            "winner": "insufficient_data",
            "decision": "insufficient_data",
            "recommendation": "collect_more_data",
            "sample_sufficient": False,
            "min_samples_per_variant": min_samples,
            "reasons": [
                f"A 组样本 {sample_a} / B 组样本 {sample_b}，"
                f"每组至少需要 {min_samples} 个样本"
            ],
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "experiment_id": str(experiment_id or ""),
        "assignment": {"strategy": "stable_hash", "variants": ["A", "B"]},
        "variant_a": variant_a,
        "variant_b": variant_b,
        "delta": delta,
        "winner": winner,
        "decision": decision,
        "recommendation": comparison.get("recommendation"),
        "sample_sufficient": True,
        "min_samples_per_variant": min_samples,
        "reasons": list(comparison.get("reasons") or []),
    }


def assignment_for_room(
    room_id: int, state: dict[str, Any] | None = None
) -> dict[str, Any]:
    """读取房间/全局配置的实验，按房间稳定分桶并给出变体约束。"""
    room_state = state if isinstance(state, dict) else {}
    room_settings = (
        room_state.get("settings")
        if isinstance(room_state.get("settings"), dict)
        else {}
    )
    experiment_id = str(
        room_settings.get("quality_experiment_id")
        or room_settings.get("quality_ab_experiment_id")
        or getattr(settings, "quality_ab_experiment_id", "")
        or ""
    ).strip()
    if not experiment_id:
        return {
            "schema_version": SCHEMA_VERSION,
            "experiment_id": "",
            "variant": "",
            "constraint": "",
            "enabled": False,
        }
    assigned = assign_variant(experiment_id, int(room_id))
    variant = str(assigned["variant"])
    constraint = ""
    if variant == "B":
        constraint = str(
            room_settings.get("quality_experiment_variant_b_constraint")
            or getattr(settings, "quality_ab_variant_b_constraint", "")
            or ""
        ).strip()
    assigned.update(
        {
            "enabled": True,
            "constraint": constraint,
        }
    )
    return assigned
