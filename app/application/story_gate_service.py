"""故事硬门槛归集：蓝图结构/投影一致性 + 回合快照关键帧/台账硬约束。

只做确定性判定，不改写状态、不把软评分当门槛；输出原始分项 gate 结果。
"""

from __future__ import annotations

from typing import Any

from app.domain.story_blueprint import (
    STAGE_ORDER,
    check_projection_drift,
    validate_blueprint,
)

STORY_GATES_SCHEMA_VERSION = "story_gates.v1"

_KEYFRAME_HARD_CODES = {
    "keyframe.schema_missing",
    "keyframe.schema_incomplete",
    "keyframe.invalid_pressure",
    "keyframe.invalid_beats",
}
_LEDGER_HARD_CODES = {
    "ledger.fact_status_conflict",
    "foreshadowing.unplanted_evidence",
    "foreshadowing.orphan_resolution",
    "foreshadowing.unplanted_payoff",
}


def _gate(ok: bool, **evidence: Any) -> dict[str, Any]:
    return {"ok": bool(ok), **evidence}


def _summarize(kind: str, gates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    failed = [name for name, gate in gates.items() if not gate.get("ok")]
    return {
        "schema_version": STORY_GATES_SCHEMA_VERSION,
        "kind": kind,
        "status": "pass" if not failed else "fail",
        "gates": gates,
        "failed_gates": failed,
    }


def blueprint_gates(
    blueprint: dict[str, Any] | None,
    run_sheet: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """蓝图硬门槛：无 error、阶段已批准、无 stale、投影不漂移。"""
    if not isinstance(blueprint, dict) or not blueprint:
        return _summarize(
            "blueprint",
            {
                "blueprint_present": _gate(False, reason="缺少 blueprint"),
            },
        )
    issues = validate_blueprint(blueprint)
    errors = [item for item in issues if item.get("severity") == "error"]
    stages = blueprint.get("stages") or {}
    statuses = {
        stage: str((stages.get(stage) or {}).get("status") or "")
        for stage in STAGE_ORDER
    }
    stale_stages = [
        stage for stage, status in statuses.items() if status == "stale"
    ]
    unapproved_stages = [
        stage
        for stage, status in statuses.items()
        if status not in {"approved", "locked"}
    ]
    gates = {
        "blueprint_valid": _gate(
            not errors,
            error_codes=[item.get("code") for item in errors[:10]],
        ),
        "blueprint_stages_approved": _gate(
            not unapproved_stages,
            statuses=statuses,
            unapproved_stages=unapproved_stages,
        ),
        "blueprint_no_stale_stages": _gate(
            not stale_stages, stale_stages=stale_stages
        ),
        "blueprint_projection_in_sync": _gate(
            not (
                check_projection_drift(blueprint, run_sheet or {})
                if run_sheet is not None
                else []
            ),
            drift=check_projection_drift(blueprint, run_sheet or {})
            if run_sheet is not None
            else [],
        ),
    }
    report = _summarize("blueprint", gates)
    report["issues"] = issues
    report["blueprint_version"] = blueprint.get("blueprint_version")
    report["blueprint_status"] = blueprint.get("status")
    report["blueprint_hash"] = blueprint.get("blueprint_hash")
    return report


def snapshot_gates(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """回合快照硬门槛：叙事未被硬拦截、关键帧/台账无硬冲突。"""
    payloads = [
        item.get("payload")
        for item in snapshots or []
        if isinstance(item, dict) and isinstance(item.get("payload"), dict)
    ]
    blocked_turns: list[str] = []
    keyframe_hard: list[dict[str, Any]] = []
    ledger_hard: list[dict[str, Any]] = []
    for payload in payloads:
        turn_id = str(payload.get("turn_id") or "")
        validation = payload.get("narration_validation") or {}
        if isinstance(validation, dict) and validation.get("blocked"):
            blocked_turns.append(turn_id)
        keyframe = payload.get("narrative_keyframe") or {}
        if isinstance(keyframe, dict):
            for issue in keyframe.get("violations") or []:
                if (
                    isinstance(issue, dict)
                    and str(issue.get("code") or "") in _KEYFRAME_HARD_CODES
                ):
                    keyframe_hard.append(
                        {
                            "turn_id": turn_id,
                            "code": issue.get("code"),
                            "detail": issue.get("detail"),
                        }
                    )
        for issue in payload.get("ledger_audit") or []:
            if (
                isinstance(issue, dict)
                and str(issue.get("code") or "") in _LEDGER_HARD_CODES
            ):
                ledger_hard.append(
                    {
                        "turn_id": turn_id,
                        "code": issue.get("code"),
                        "detail": issue.get("detail"),
                    }
                )
    gates = {
        "narration_not_blocked": _gate(
            not blocked_turns, turn_ids=blocked_turns[:20]
        ),
        "keyframe_hard_constraints": _gate(
            not keyframe_hard, issues=keyframe_hard[:20]
        ),
        "ledger_hard_constraints": _gate(
            not ledger_hard, issues=ledger_hard[:20]
        ),
    }
    report = _summarize("snapshots", gates)
    report["snapshot_count"] = len(payloads)
    return report


def narrative_quality_gates(
    evaluation: dict[str, Any] | str | None,
) -> dict[str, Any]:
    """叙事质量硬门槛：只把 error 级叙事问题作为 gate 失败，warning 留作提示。

    `evaluation` 可以是评测子中台报告，也可以直接传完整故事 `.md`
    （仅跑确定性快检，不调用模型）。
    """
    from app.domain.narrative_quality_platform import (
        RUBRIC_DIMENSIONS,
        parse_story_markdown,
    )

    if isinstance(evaluation, str):
        from app.application.narrative_eval_platform import evaluate_parsed_story

        report = evaluate_parsed_story(
            parse_story_markdown(evaluation), use_llm=False
        )
    elif isinstance(evaluation, dict):
        report = evaluation
    else:
        report = {}
    findings = [
        item
        for item in (
            report.get("findings")
            or (report.get("deterministic") or {}).get("findings")
            or []
        )
        if isinstance(item, dict)
    ]
    errors = [item for item in findings if item.get("severity") == "error"]
    warnings = [item for item in findings if item.get("severity") == "warning"]
    gates = {
        "no_p0_errors": _gate(
            not errors,
            count=len(errors),
            codes=[str(item.get("code") or "") for item in errors[:10]],
        )
    }
    for dimension in RUBRIC_DIMENSIONS:
        dim_id = str(dimension["id"])
        dim_errors = [
            item for item in errors if str(item.get("dimension") or "") == dim_id
        ]
        gates[f"{dim_id}_error_free"] = _gate(
            not dim_errors,
            codes=[str(item.get("code") or "") for item in dim_errors[:8]],
        )
    summary = _summarize("narrative_quality", gates)
    overall = report.get("overall") if isinstance(report.get("overall"), dict) else {}
    summary.update(
        {
            "score": overall.get("score"),
            "passed": overall.get("passed"),
            "rubric_version": report.get("rubric_version") or "",
            "warnings": [
                str(item.get("code") or "")
                for item in warnings[:20]
            ],
            "finding_count": len(findings),
        }
    )
    return summary


def aggregate_gates(
    *,
    blueprint: dict[str, Any] | None = None,
    run_sheet: dict[str, Any] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
    narrative_quality: dict[str, Any] | str | None = None,
) -> dict[str, Any]:
    reports = []
    if blueprint is not None:
        reports.append(blueprint_gates(blueprint, run_sheet))
    if snapshots is not None:
        reports.append(snapshot_gates(snapshots))
    if narrative_quality is not None:
        reports.append(narrative_quality_gates(narrative_quality))
    failed = [
        f"{report['kind']}.{name}"
        for report in reports
        for name in report.get("failed_gates") or []
    ]
    return {
        "schema_version": STORY_GATES_SCHEMA_VERSION,
        "kind": "aggregate",
        "status": "pass" if not failed else "fail",
        "failed_gates": failed,
        "reports": reports,
    }
