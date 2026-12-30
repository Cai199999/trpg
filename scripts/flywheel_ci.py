#!/usr/bin/env python3
"""飞轮 CI/定时入口：校验四档故事与 Agent 基线，输出 promote/reject/rollback 建议。

默认读取 `data/golden/flywheel/` 下已固化的真实模型基线；
若基线缺失、含 mock、硬门槛失败或出现回归建议，返回非零退出码。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_BASELINES = (
    ROOT / "data" / "golden" / "flywheel" / "v4_story_30.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_45.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_60.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_long.json",
    ROOT / "data" / "golden" / "flywheel" / "agent_story.json",
    ROOT / "data" / "golden" / "flywheel" / "agent_host.json",
    ROOT / "data" / "golden" / "flywheel" / "agent_kp.json",
    ROOT / "data" / "golden" / "flywheel" / "agent_ai_player.json",
)


def evaluate_baseline(
    path: Path,
    *,
    allow_mock: bool = False,
    current_code_version: str = "",
) -> dict[str, Any]:
    from app.application.flywheel_service import experiment_metadata

    issues: list[str] = []
    if not path.exists():
        return {
            "path": str(path),
            "status": "missing",
            "recommendation": "reject",
            "issues": ["基线文件不存在"],
            "experiment": experiment_metadata(baseline_path=str(path)),
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {
            "path": str(path),
            "status": "invalid",
            "recommendation": "reject",
            "issues": [f"基线读取失败：{exc}"],
            "experiment": experiment_metadata(baseline_path=str(path)),
        }
    is_agent = bool(data.get("agent_type"))
    hard = data.get("hard_pass") if is_agent else data.get("hard_flywheel")
    hard_pass = bool((hard or {}).get("passed", not is_agent and False))
    # 基线时效与样本量检查。
    warnings: list[str] = []
    try:
        from app.config import settings as _baseline_settings

        max_age_days = int(
            getattr(_baseline_settings, "flywheel_baseline_max_age_days", 60)
            or 60
        )
        min_samples = int(
            getattr(_baseline_settings, "flywheel_baseline_min_samples", 4)
            or 4
        )
    except Exception:  # noqa: BLE001
        max_age_days, min_samples = 60, 4
    baseline_age_days: float | None = None
    generated_at = str(data.get("generated_at") or "")
    if generated_at:
        try:
            from datetime import datetime as _dt, timezone as _tz

            parsed_time = _dt.fromisoformat(generated_at)
            if parsed_time.tzinfo is None:
                parsed_time = parsed_time.replace(tzinfo=_tz.utc)
            baseline_age_days = round(
                (_dt.now(_tz.utc) - parsed_time).total_seconds() / 86400.0,
                1,
            )
            if baseline_age_days > max_age_days:
                issues.append(
                    f"基线已过期：{baseline_age_days} 天 > {max_age_days} 天"
                )
        except ValueError:
            warnings.append("基线 generated_at 格式无法解析")
    else:
        warnings.append("基线缺少 generated_at")
    sample_count = int(
        data.get("samples") or data.get("rooms_completed") or 0
    )
    if sample_count and sample_count < min_samples:
        warnings.append(
            f"基线样本数 {sample_count} 低于建议最小值 {min_samples}"
        )
    if not hard_pass:
        issues.extend(
            [str(item) for item in (hard or {}).get("reasons") or []]
            or ["硬门槛未通过"]
        )
    if data.get("mock") and not allow_mock:
        issues.append("基线含 mock，不能作为真实交付基线")
    promotion = data.get("promotion") if isinstance(data.get("promotion"), dict) else {}
    decision = str(promotion.get("decision") or ("promote" if hard_pass else "reject"))
    recommendation = str(
        promotion.get("recommendation")
        or (
            "rollback"
            if promotion.get("regression")
            else "promote"
            if decision == "promote"
            else "reject"
        )
    )
    baseline_experiment = (
        data.get("experiment") if isinstance(data.get("experiment"), dict) else {}
    )
    current_experiment = experiment_metadata(
        tier=str(data.get("tier") or data.get("agent_type") or ""),
        samples=int(data.get("samples") or data.get("rooms_completed") or 0),
        baseline_path=str(path),
    )
    drift = {}
    if baseline_experiment.get("code_version") and current_code_version:
        drift = {
            "baseline_code_version": baseline_experiment.get("code_version"),
            "current_code_version": current_code_version,
            "changed": baseline_experiment.get("code_version") != current_code_version,
        }
    status = "pass" if not issues and recommendation == "promote" else "fail"
    if not baseline_experiment:
        issues.append("基线缺少 experiment 元数据（旧基线）")
        if status == "pass":
            status = "warn"
    return {
        "path": str(path),
        "kind": "agent" if is_agent else "story",
        "tier": data.get("tier") or data.get("agent_type") or "",
        "provider": data.get("provider"),
        "model": data.get("model"),
        "hard_pass": hard_pass,
        "decision": decision,
        "recommendation": recommendation,
        "rollback_recommended": recommendation == "rollback",
        "baseline_generated_at": data.get("generated_at", ""),
        "experiment": current_experiment,
        "baseline_experiment": baseline_experiment,
        "experiment_drift": drift,
        "issues": issues,
        "warnings": warnings,
        "baseline_age_days": baseline_age_days,
        "sample_count": sample_count,
        "status": status,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="飞轮 CI / 定时检查入口")
    parser.add_argument(
        "--baseline",
        action="append",
        default=None,
        help="指定基线文件（可多次）；默认检查 data/golden/flywheel 全部基线",
    )
    parser.add_argument("--allow-mock", action="store_true", help="允许 mock 基线（仅链路）")
    parser.add_argument("--json-out", default="", help="可选输出 JSON 路径")
    args = parser.parse_args(argv)

    from app.application.flywheel_service import (
        assist_quality_metrics,
        code_revision_info,
        story_chain_quality_metrics,
    )

    paths = (
        [Path(item) for item in args.baseline]
        if args.baseline
        else list(DEFAULT_BASELINES)
    )
    current = code_revision_info()
    rows = [
        evaluate_baseline(
            path,
            allow_mock=args.allow_mock,
            current_code_version=str(current.get("code_version") or ""),
        )
        for path in paths
    ]
    rollback = [row["path"] for row in rows if row.get("rollback_recommended")]
    failed = [row["path"] for row in rows if row.get("status") in {"fail", "missing", "invalid"}]
    split_flywheels: dict[str, dict[str, Any]] = {}
    for agent_type in ("story_agent", "host_agent"):
        matched = next(
            (row for row in rows if row.get("tier") == agent_type), None
        )
        if matched is None:
            continue
        split_flywheels[agent_type] = {
            "path": matched["path"],
            "status": matched["status"],
            "hard_pass": matched["hard_pass"],
            "decision": matched["decision"],
            "recommendation": matched["recommendation"],
            "rollback_recommended": matched["rollback_recommended"],
            "issues": list(matched.get("issues") or []),
        }
    assist_quality = assist_quality_metrics()
    if assist_quality.get("hard_cases_total") and not assist_quality.get(
        "quality_gate_passed"
    ):
        failed = [*failed, "assist_quality"]
    story_chain_quality = story_chain_quality_metrics()
    try:
        from app.config import settings as _settings

        min_samples = int(
            getattr(_settings, "flywheel_story_chain_min_samples", 5) or 5
        )
        min_pass_rate = float(
            getattr(_settings, "flywheel_story_chain_min_pass_rate", 0.8) or 0.8
        )
    except Exception:  # noqa: BLE001
        min_samples, min_pass_rate = 5, 0.8
    release_evaluations = (
        int(story_chain_quality.get("release_evaluations"))
        if "release_evaluations" in story_chain_quality
        else int(story_chain_quality.get("evaluations") or 0)
    )
    release_pass_rate = (
        float(story_chain_quality.get("release_pass_rate") or 0.0)
        if "release_pass_rate" in story_chain_quality
        else float(story_chain_quality.get("pass_rate") or 0.0)
    )
    if release_evaluations >= min_samples and release_pass_rate < min_pass_rate:
        failed = [*failed, "story_chain_quality"]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_revision": current,
        "ci_status": "pass" if not failed and not rollback else "fail",
        "recommendation": (
            "rollback" if rollback else "reject" if failed else "promote"
        ),
        "rollback_targets": rollback,
        "failed_baselines": failed,
        "split_flywheels": split_flywheels,
        "assist_quality": assist_quality,
        "story_chain_quality": story_chain_quality,
        "baselines": rows,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["ci_status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
