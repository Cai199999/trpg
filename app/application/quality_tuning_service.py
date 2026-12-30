"""质量自动调优器：把评测/归因/失败码转成可执行调优建议与安全自动动作。

边界：
- 自动动作仅限经验卡生命周期（高频候选自动验证、正向归因 validated→active、
  负向归因 active→retired），不直接改代码提示词或模型；
- 提示词、模型与预算类调优以建议形式输出，仍需人工评审后落地；
- 所有动作可追溯（经验卡 review_history 记录原因）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.application.narrative_data_platform import NarrativeDataPlatform
from app.application.narrative_experience_service import NarrativeExperienceService
from app.config import settings
from app.domain.narrative_quality_platform import (
    DETERMINISTIC_EXPERIENCE_TEMPLATES,
)
from app.infrastructure.db.models import (
    NarrativeExperience,
    NarrativeExperienceAttribution,
)
from app.infrastructure.db.session import db_session

SCHEMA_VERSION = "quality_tuning.v1"


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _latest_attributions() -> dict[int, dict[str, Any]]:
    min_samples = max(
        1,
        int(getattr(settings, "experience_attribution_min_samples", 2) or 2),
    )
    with db_session() as session:
        rows = list(
            session.scalars(
                select(NarrativeExperienceAttribution).order_by(
                    NarrativeExperienceAttribution.id.desc()
                )
            ).all()
        )
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        exp_id = int(row.experience_id or 0)
        if not exp_id or row.contribution_score is None:
            continue
        grouped.setdefault(exp_id, []).append(
            {
                "attribution_id": row.id,
                "suite_id": row.suite_id,
                "contribution_score": float(row.contribution_score),
                "score_delta": row.score_delta,
                "pass_rate_delta": row.pass_rate_delta,
                "decision": row.decision,
            }
        )
    summaries: dict[int, dict[str, Any]] = {}
    for exp_id, items in grouped.items():
        recent = items[:min_samples]
        if len(recent) < min_samples:
            continue
        mean_contribution = round(
            sum(item["contribution_score"] for item in recent) / len(recent), 3
        )
        summaries[exp_id] = {
            "attribution_id": recent[0]["attribution_id"],
            "suite_id": recent[0]["suite_id"],
            "samples": len(recent),
            "contribution_score": mean_contribution,
            "score_delta": recent[0]["score_delta"],
            "pass_rate_delta": recent[0]["pass_rate_delta"],
            "decision": recent[0]["decision"],
        }
    return summaries


def analyze() -> dict[str, Any]:
    from app.application.flywheel_service import (
        narrative_quality_metrics,
        story_chain_quality_metrics,
    )
    from app.application.non_narrative_eval_platform import (
        NonNarrativeEvaluationPlatform,
    )
    from app.application.other_eval_platform import OtherEvaluationPlatform
    from app.application import semantic_review_platform

    data = NarrativeDataPlatform()
    experiences = data.list_experiences(limit=500)
    attributions = _latest_attributions()
    chain_metrics = story_chain_quality_metrics()
    narrative_metrics = narrative_quality_metrics()
    non_narrative = NonNarrativeEvaluationPlatform().summary()
    other_eval = OtherEvaluationPlatform().summary()
    semantic_review = semantic_review_platform.summary(window_days=30)
    proposals: list[dict[str, Any]] = []
    threshold = max(
        1,
        int(getattr(settings, "experience_auto_validate_min_occurrences", 3) or 3),
    )
    for item in experiences:
        exp_id = int(item.get("experience_id") or item.get("id") or 0)
        status = str(item.get("status") or "")
        occurrences = int(item.get("occurrences") or 0)
        if status == "candidate" and occurrences >= threshold:
            proposals.append(
                {
                    "id": f"promote_candidate:{exp_id}",
                    "area": "experience",
                    "action": "validate_candidate",
                    "target": f"experience:{exp_id}",
                    "rationale": (
                        f"负向评测/反馈重复出现 {occurrences} 次（阈值 {threshold}，"
                        f"来源 {item.get('source') or 'unknown'}）"
                    ),
                    "auto_applicable": True,
                    "evidence": {
                        "occurrences": occurrences,
                        "threshold": threshold,
                        "source": item.get("source") or "",
                    },
                }
            )
        attribution = attributions.get(exp_id)
        min_abs = float(
            getattr(
                settings, "experience_attribution_min_abs_contribution", 0.25
            )
            or 0.25
        )
        if status == "validated" and attribution and isinstance(
            attribution.get("contribution_score"), (int, float)
        ) and float(attribution["contribution_score"]) >= min_abs:
            proposals.append(
                {
                    "id": f"activate_validated:{exp_id}",
                    "area": "experience",
                    "action": "activate_experience",
                    "target": f"experience:{exp_id}",
                    "rationale": (
                        "配对消融贡献为正："
                        f"+{float(attribution['contribution_score']):.2f}"
                    ),
                    "auto_applicable": True,
                    "evidence": attribution,
                }
            )
        if status == "active" and attribution and isinstance(
            attribution.get("contribution_score"), (int, float)
        ) and float(attribution["contribution_score"]) <= -min_abs:
            proposals.append(
                {
                    "id": f"retire_active:{exp_id}",
                    "area": "experience",
                    "action": "retire_experience",
                    "target": f"experience:{exp_id}",
                    "rationale": (
                        "配对消融贡献为负："
                        f"{float(attribution['contribution_score']):.2f}"
                    ),
                    "auto_applicable": True,
                    "evidence": attribution,
                }
            )
    for code, count in (
        (chain_metrics.get("hard_gate_failure_counts") or {}).items()
    ):
        if int(count or 0) <= 0:
            continue
        template = DETERMINISTIC_EXPERIENCE_TEMPLATES.get(str(code)) or {}
        proposals.append(
            {
                "id": f"prompt_constraint:{code}",
                "area": "prompt",
                "action": "add_prompt_constraint",
                "target": str(code),
                "rationale": (
                    f"故事链路失败码 {code} 出现 {int(count)} 次；建议把对应经验约束"
                    "加入生成/收束提示词并走回归验证"
                ),
                "auto_applicable": False,
                "evidence": {
                    "count": int(count),
                    "suggested_constraint": template.get("constraint_text") or "",
                },
            }
        )
    for item in non_narrative.get("items") or []:
        if not isinstance(item, dict) or item.get("status") != "attention":
            continue
        proposals.append(
            {
                "id": f"non_narrative_attention:{item.get('id')}",
                "area": "platform",
                "action": "investigate_attention",
                "target": str(item.get("id") or ""),
                "rationale": "非叙事维度告警，需要排查规则/多人/UI/性能原因",
                "auto_applicable": False,
                "evidence": item.get("metrics") or {},
            }
        )
    for item in other_eval.get("items") or []:
        if not isinstance(item, dict) or item.get("status") != "attention":
            continue
        proposals.append(
            {
                "id": f"other_eval_attention:{item.get('id')}",
                "area": "platform",
                "action": "investigate_attention",
                "target": str(item.get("id") or ""),
                "rationale": (
                    f"其他测评维度 {item.get('id')} 告警，需要排查在线质量/降级/硬门槛"
                ),
                "auto_applicable": False,
                "evidence": item.get("metrics") or {},
            }
        )
    semantic_min = max(
        1,
        int(getattr(settings, "semantic_review_tuning_min_samples", 5) or 5),
    )
    if int(semantic_review.get("total") or 0) >= semantic_min:
        error_threshold = float(
            getattr(settings, "semantic_review_attention_error_rate", 0.2) or 0.2
        )
        fail_threshold = float(
            getattr(settings, "semantic_review_attention_fail_rate", 0.2) or 0.2
        )
        if float(semantic_review.get("error_rate") or 0) > error_threshold:
            proposals.append(
                {
                    "id": "semantic_review:model_errors",
                    "area": "platform",
                    "action": "investigate_model_errors",
                    "target": "semantic_review",
                    "rationale": (
                        "运行期语义审核模型错误率 "
                        f"{semantic_review.get('error_rate')} 高于 {error_threshold}"
                    ),
                    "auto_applicable": False,
                    "evidence": {
                        "total": semantic_review.get("total"),
                        "errors": semantic_review.get("errors"),
                        "error_rate": semantic_review.get("error_rate"),
                    },
                }
            )
        if float(semantic_review.get("fail_rate") or 0) > fail_threshold:
            proposals.append(
                {
                    "id": "semantic_review:contradictions",
                    "area": "prompt",
                    "action": "add_consistency_guard",
                    "target": "narration",
                    "rationale": (
                        "运行期语义审核矛盾失败率 "
                        f"{semantic_review.get('fail_rate')} 高于 {fail_threshold}；"
                        "建议复核叙事提示词/状态账本并补充一致性约束经验"
                    ),
                    "auto_applicable": False,
                    "evidence": {
                        "total": semantic_review.get("total"),
                        "failed": semantic_review.get("failed"),
                        "fail_rate": semantic_review.get("fail_rate"),
                        "issue_codes": semantic_review.get("issue_codes"),
                    },
                }
            )
    if narrative_metrics.get("samples") and (
        narrative_metrics.get("pass_rate") is not None
        and float(narrative_metrics.get("pass_rate") or 0) < 0.8
    ):
        proposals.append(
            {
                "id": "prompt_review:narrative_quality",
                "area": "prompt",
                "action": "review_prompt_or_model",
                "target": "story_generation",
                "rationale": (
                    "叙事质量中台通过率 "
                    f"{narrative_metrics.get('pass_rate')} 低于 0.8"
                ),
                "auto_applicable": False,
                "evidence": {
                    "pass_rate": narrative_metrics.get("pass_rate"),
                    "average_score": narrative_metrics.get("average_score"),
                    "hard_gate_failure_counts": narrative_metrics.get(
                        "hard_gate_failure_counts"
                    ),
                },
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(),
        "evidence": {
            "story_chain_quality": chain_metrics,
            "narrative_quality": {
                key: narrative_metrics.get(key)
                for key in (
                    "samples",
                    "passed",
                    "pass_rate",
                    "average_score",
                    "hard_gate_failure_counts",
                )
            },
            "non_narrative_attention": [
                item.get("id")
                for item in (non_narrative.get("items") or [])
                if isinstance(item, dict) and item.get("status") == "attention"
            ],
            "other_eval_attention": [
                item.get("id")
                for item in (other_eval.get("items") or [])
                if isinstance(item, dict) and item.get("status") == "attention"
            ],
            "semantic_review": {
                key: semantic_review.get(key)
                for key in (
                    "window_days",
                    "total",
                    "ok_calls",
                    "passed",
                    "failed",
                    "errors",
                    "pass_rate",
                    "fail_rate",
                    "error_rate",
                    "issue_codes",
                )
            },
            "attributions": len(attributions),
        },
        "proposals": proposals,
        "auto_applicable_count": sum(
            1 for item in proposals if item.get("auto_applicable")
        ),
    }


def apply_safe() -> dict[str, Any]:
    """执行安全的经验卡生命周期动作；不改提示词或模型代码。"""
    experience_service = NarrativeExperienceService()
    data = NarrativeDataPlatform()
    promoted_candidates = experience_service.auto_promote_candidates()
    attributions = _latest_attributions()
    experiences = data.list_experiences(limit=500)
    activated: list[dict[str, Any]] = []
    retired: list[dict[str, Any]] = []
    for item in experiences:
        exp_id = int(item.get("experience_id") or item.get("id") or 0)
        status = str(item.get("status") or "")
        attribution = attributions.get(exp_id)
        if not attribution or exp_id <= 0:
            continue
        contribution = attribution.get("contribution_score")
        min_abs = float(
            getattr(
                settings, "experience_attribution_min_abs_contribution", 0.25
            )
            or 0.25
        )
        if (
            status == "validated"
            and isinstance(contribution, (int, float))
            and float(contribution) >= min_abs
        ):
            updated = data.update_experience_status(
                exp_id,
                "active",
                f"auto tune: positive attribution contribution={float(contribution):.2f}",
            )
            if isinstance(updated, dict) and not updated.get("error"):
                activated.append(updated)
        elif (
            status == "active"
            and isinstance(contribution, (int, float))
            and float(contribution) <= -min_abs
        ):
            updated = data.update_experience_status(
                exp_id,
                "retired",
                f"auto tune: negative attribution contribution={float(contribution):.2f}",
            )
            if isinstance(updated, dict) and not updated.get("error"):
                retired.append(updated)
    return {
        "schema_version": SCHEMA_VERSION,
        "applied_at": _iso(),
        "candidate_validation": promoted_candidates,
        "activated": activated,
        "retired": retired,
        "prompt_or_model_changes": "not_applied_requires_human_review",
    }
