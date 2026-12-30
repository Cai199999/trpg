"""叙事质量中台·已生效经验回流与回归评估。

- `generation_context`：只读取 status=active 的脱敏经验卡，生成故事提示词约束；
- `regression`：按基线与候选评测集合比较分数/通过率/硬门槛/维度分，给出
  promote / reject / rollback，供经验卡生效或回滚决策。
"""

from __future__ import annotations

from typing import Any

from app.application.narrative_data_platform import NarrativeDataPlatform
from app.config import settings
from app.domain.narrative_quality_platform import (
    PLATFORM_SCHEMA_VERSION,
    build_generation_experience_context,
    decide_narrative_regression,
)


class NarrativeExperienceService:
    def __init__(self, data_platform: NarrativeDataPlatform | None = None) -> None:
        self.data = data_platform or NarrativeDataPlatform()

    def generation_context(self, limit: int = 50) -> dict[str, Any]:
        """读取 active 经验卡并构建生成侧结构约束；任何读取失败都不阻断生成。"""
        try:
            cards = self.data.list_experiences(status="active", limit=limit)
        except Exception:  # noqa: BLE001 - 经验回流不可用不能阻断主流程
            cards = []
        return build_generation_experience_context(cards, max_entries=limit)

    def generation_context_for_ids(
        self, experience_ids: list[int], limit: int = 50
    ) -> dict[str, Any]:
        """只读取指定 id 的 active 经验卡，用于经验卡消融/归因实验。"""
        selected_ids = {
            int(item or 0)
            for item in (experience_ids or [])
            if int(item or 0) > 0
        }
        try:
            cards = self.data.list_experiences(status="active", limit=max(limit, 500))
        except Exception:  # noqa: BLE001
            cards = []
        selected = [
            card
            for card in cards
            if int(card.get("experience_id") or card.get("id") or 0) in selected_ids
        ]
        # 保持与整体 active 上下文一致的条数上限，避免子集实验口径漂移。
        return build_generation_experience_context(selected, max_entries=limit)

    def _metrics(self, evaluation_ids: list[int]) -> dict[str, Any]:
        unique_ids: list[int] = []
        for raw in evaluation_ids or []:
            value = int(raw or 0)
            if value > 0 and value not in unique_ids:
                unique_ids.append(value)
        missing: list[int] = []
        scores: list[float] = []
        passed_count = 0
        hard_failed = 0
        dim_values: dict[str, list[float]] = {}
        issue_counts: dict[str, int] = {}
        for evaluation_id in unique_ids:
            row = self.data.get_evaluation(evaluation_id)
            if row is None:
                missing.append(evaluation_id)
                continue
            report = row.get("report") if isinstance(row.get("report"), dict) else {}
            overall = report.get("overall") if isinstance(report.get("overall"), dict) else {}
            if isinstance(overall.get("score"), (int, float)):
                scores.append(float(overall["score"]))
            if bool(overall.get("passed")):
                passed_count += 1
            if overall.get("hard_gate_failed"):
                hard_failed += 1
            llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
            dimensions = llm.get("dimensions") if isinstance(llm.get("dimensions"), dict) else {}
            for key, value in dimensions.items():
                if isinstance(value, dict) and isinstance(value.get("score"), (int, float)):
                    dim_values.setdefault(str(key), []).append(float(value["score"]))
            for finding in report.get("findings") or []:
                if isinstance(finding, dict):
                    key = f"{finding.get('dimension') or 'unknown'}:{finding.get('severity') or 'warning'}"
                    issue_counts[key] = issue_counts.get(key, 0) + 1
        samples = len(unique_ids) - len(missing)

        def _std(values: list[float]) -> float | None:
            if len(values) < 2:
                return None
            mean = sum(values) / len(values)
            variance = sum((item - mean) ** 2 for item in values) / (len(values) - 1)
            return round(max(0.0, variance) ** 0.5, 3)

        return {
            "evaluation_ids": unique_ids,
            "missing_ids": missing,
            "samples": samples,
            "average_score": round(sum(scores) / len(scores), 2) if scores else None,
            "score_values": [round(item, 2) for item in scores],
            "score_std": _std(scores),
            "pass_rate": round(passed_count / samples, 3) if samples else 0.0,
            "passed": passed_count,
            "hard_failed": hard_failed,
            "dimension_scores": {
                key: round(sum(values) / len(values), 2)
                for key, values in sorted(dim_values.items())
                if values
            },
            "dimension_values": {
                key: [round(item, 2) for item in values]
                for key, values in sorted(dim_values.items())
                if values
            },
            "dimension_stds": {
                key: _std(values)
                for key, values in sorted(dim_values.items())
                if values
            },
            "issue_counts": dict(sorted(issue_counts.items())),
        }

    def rollout(
        self,
        baseline_evaluation_ids: list[int],
        candidate_evaluation_ids: list[int],
        experience_ids: list[int] | None = None,
        *,
        apply: bool = True,
    ) -> dict[str, Any]:
        """回归决策并可选批量应用经验卡生命周期（promote/rollback/reject）。"""
        regression = self.regression(
            baseline_evaluation_ids, candidate_evaluation_ids
        )
        decision = str(regression.get("decision") or "reject")
        selected_ids = [int(item or 0) for item in (experience_ids or [])]
        if not selected_ids:
            context = self.generation_context()
            selected_ids = [
                int(item["experience_id"])
                for item in context.get("constraints") or []
                if item.get("experience_id") is not None
            ]
        reason = "；".join(str(item) for item in regression.get("reasons") or [])
        if apply:
            applied = self.data.apply_experience_rollout(
                selected_ids, decision, reason
            )
        else:
            applied = {
                "decision": decision,
                "updated": 0,
                "items": [
                    {
                        "experience_id": item,
                        "applied": False,
                        "skipped_reason": "dry_run",
                    }
                    for item in selected_ids
                ],
            }
        return {
            **regression,
            "rollout": {
                "apply": bool(apply),
                "decision": decision,
                "reason": reason,
                "experience_ids": selected_ids,
                **applied,
            },
        }

    def auto_promote_candidates(
        self, *, min_occurrences: int | None = None
    ) -> dict[str, Any]:
        """按出现次数将高频 candidate 经验卡自动推进为 validated（active 仍需回归/rollout）。"""
        threshold = max(
            1,
            int(
                min_occurrences
                if min_occurrences is not None
                else getattr(settings, "experience_auto_validate_min_occurrences", 3)
                or 3
            ),
        )
        items = self.data.list_experiences(status="candidate", limit=500)
        promoted: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in items:
            experience_id = int(
                item.get("experience_id") or item.get("id") or 0
            )
            if experience_id <= 0:
                continue
            occurrences = int(item.get("occurrences") or 0)
            if occurrences < threshold:
                skipped.append(
                    {
                        "experience_id": experience_id,
                        "occurrences": occurrences,
                        "reason": "below_threshold",
                    }
                )
                continue
            updated = self.data.update_experience_status(
                experience_id,
                "validated",
                f"auto validate: occurrences={occurrences} >= {threshold}",
            )
            if isinstance(updated, dict) and not updated.get("error"):
                promoted.append(updated)
        return {
            "schema_version": "narrative_experience_auto_promote.v1",
            "min_occurrences": threshold,
            "scanned": len(items),
            "promoted_count": len(promoted),
            "promoted": promoted,
            "skipped": skipped,
        }

    def calibration_export(
        self,
        *,
        limit: int = 50,
        include_markdown: bool = True,
        unique_titles: bool = True,
    ) -> dict[str, Any]:
        return self.data.calibration_export(
            limit=limit,
            include_markdown=include_markdown,
            unique_titles=unique_titles,
        )

    def compare_evaluation_sets(
        self,
        baseline_evaluation_ids: list[int],
        candidate_evaluation_ids: list[int],
    ) -> dict[str, Any]:
        """只聚合两组评测并给出决策，不附带当前 active 经验上下文。"""
        before = self._metrics(baseline_evaluation_ids)
        after = self._metrics(candidate_evaluation_ids)
        decision = decide_narrative_regression(before, after)
        return {
            "baseline": before,
            "candidate": after,
            "delta": {
                "score_delta": decision.get("score_delta"),
                "pass_rate_delta": decision.get("pass_rate_delta"),
                "hard_failed_delta": decision.get("hard_failed_delta"),
                "dimension_deltas": decision.get("dimension_deltas") or {},
                "statistics": decision.get("statistics") or {},
                "ignored_dimension_drops": list(
                    decision.get("ignored_dimension_drops") or []
                ),
            },
            "statistics": decision.get("statistics") or {},
            "ignored_dimension_drops": list(
                decision.get("ignored_dimension_drops") or []
            ),
            "decision": decision.get("decision"),
            "recommendation": decision.get("recommendation"),
            "reasons": list(decision.get("reasons") or []),
        }

    def regression(
        self,
        baseline_evaluation_ids: list[int],
        candidate_evaluation_ids: list[int],
    ) -> dict[str, Any]:
        compared = self.compare_evaluation_sets(
            baseline_evaluation_ids, candidate_evaluation_ids
        )
        context = self.generation_context()
        return {
            "schema_version": "narrative_regression.v1",
            "platform_schema_version": PLATFORM_SCHEMA_VERSION,
            **compared,
            "active_experience_context": {
                "count": context.get("count", 0),
                "fingerprint": context.get("fingerprint", ""),
                "experience_ids": [
                    item.get("experience_id")
                    for item in context.get("constraints") or []
                    if item.get("experience_id") is not None
                ],
            },
        }
