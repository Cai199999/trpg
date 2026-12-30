"""飞轮基线校准与新鲜度报告。

职责：
- 扫描四档故事与 Agent 基线 JSON，汇总模型/样本数/生成时间/硬门槛/是否 mock；
- 对 story_* 档位读取每个房间的 metrics 分布（mean/std/min/max），
  对照 STORY_TIERS 当前阈值给出基于样本噪声的建议阈值；
- 对 Agent 子飞轮读取 AGENT_COMPARE_RULES 阈值与 summary 基线值；
- 只输出报告与建议，不自动改阈值/基线文件。
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.domain.story_flywheel import AGENT_COMPARE_RULES, get_tier_config

SCHEMA_VERSION = "flywheel_calibration.v1"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = ROOT / "data" / "golden" / "flywheel"

STORY_FILES = tuple(f"v4_{tier}.json" for tier in ("story_30", "story_45", "story_60", "story_long"))
AGENT_FILES = (
    "agent_story.json",
    "agent_host.json",
    "agent_kp.json",
    "agent_ai_player.json",
)

# STORY_TIERS thresholds key -> (summary metric, direction)
STORY_THRESHOLD_METRICS: dict[str, tuple[str, str]] = {
    "max_completion_drop": ("completion_rate", "drop"),
    "max_recall_drop": ("required_fact_recall_avg", "drop"),
    "max_anchor_drop": ("anchor_hit_rate", "drop"),
    "max_contradiction_increase": ("contradictions", "increase"),
    "max_tool_failure_increase": ("tool_failures", "increase"),
    "max_clue_visibility_drop": ("clue_source_visibility_avg", "drop"),
    "max_story_depth_drop": ("story_depth_profile_complete_rate", "drop"),
    "max_foreshadowing_overdue_increase": ("foreshadowing_overdue", "increase"),
}


def _now_utc(now: datetime | None = None) -> datetime:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_time(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metric_values(
    details: list[Any], metric: str, *, summary: dict[str, Any]
) -> tuple[list[float], str]:
    values: list[float] = []
    for row in details:
        if not isinstance(row, dict):
            continue
        metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        raw = metrics.get(metric)
        if raw is None and metric == "completion_rate" and "completed" in metrics:
            raw = 1.0 if metrics.get("completed") else 0.0
        if isinstance(raw, bool):
            values.append(1.0 if raw else 0.0)
        elif isinstance(raw, (int, float)):
            values.append(float(raw))
    if values:
        return values, "details"
    raw_summary = summary.get(metric)
    if isinstance(raw_summary, (int, float)) and not isinstance(raw_summary, bool):
        return [float(raw_summary)], "summary"
    return [], "none"


def _distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "sample_count": 0,
            "mean": None,
            "std": None,
            "min": None,
            "max": None,
            "values": [],
        }
    mean = sum(values) / len(values)
    if len(values) >= 2:
        variance = sum((item - mean) ** 2 for item in values) / (len(values) - 1)
        std = math.sqrt(max(0.0, variance))
    else:
        std = 0.0
    return {
        "sample_count": len(values),
        "mean": round(mean, 3),
        "std": round(std, 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "values": [round(item, 3) for item in values],
    }


def _suggested_threshold(
    current: float | int,
    direction: str,
    std: float | None,
    sigma_multiplier: float,
) -> float | int:
    if std is None or std <= 0:
        return current
    floor = sigma_multiplier * float(std)
    if direction == "increase":
        suggested = max(int(current), int(math.ceil(floor)))
        return int(suggested)
    suggested = round(max(float(current), floor), 3)
    return suggested


def _threshold_entry(
    metric: str,
    *,
    direction: str,
    current_threshold: float | int,
    values: list[float],
    source: str,
    summary_value: Any,
    sigma_multiplier: float,
) -> dict[str, Any]:
    dist = _distribution(values)
    suggested = _suggested_threshold(
        current_threshold, direction, dist["std"], sigma_multiplier
    )
    changed = float(suggested) > float(current_threshold) + 1e-9
    return {
        "metric": metric,
        "direction": direction,
        "current_threshold": current_threshold,
        "suggested_threshold": suggested,
        "review_recommended": changed,
        "basis": (
            f"max(current, {sigma_multiplier} × 房间样本 std)"
            if direction == "drop"
            else f"max(current, ceil({sigma_multiplier} × 房间样本 std))"
        ),
        "baseline_summary_value": summary_value,
        "sample_source": source,
        **dist,
    }


def _evaluate_file(
    path: Path,
    *,
    now: datetime,
    max_age_days: int,
    min_samples: int,
    sigma_multiplier: float,
) -> dict[str, Any]:
    rel = str(path)
    base = {
        "name": path.stem,
        "path": rel,
        "exists": path.exists(),
        "kind": "",
        "tier": "",
        "model": "",
        "provider": "",
        "generated_at": "",
        "age_days": None,
        "freshness": "unknown",
        "samples": 0,
        "min_samples": min_samples,
        "sample_status": "unknown",
        "mock": False,
        "hard_pass": None,
        "issues": [],
        "thresholds": {},
    }
    if not path.exists():
        base["issues"] = ["baseline_missing"]
        return base
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        base["issues"] = [f"baseline_invalid:{exc}"]
        return base
    if not isinstance(data, dict):
        base["issues"] = ["baseline_invalid:not_object"]
        return base
    is_agent = bool(data.get("agent_type"))
    kind = "agent" if is_agent else "story"
    tier = str(data.get("tier") or data.get("agent_type") or path.stem)
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    details = data.get("details") if isinstance(data.get("details"), list) else []
    hard = data.get("hard_pass") if is_agent else data.get("hard_flywheel")
    hard_pass = bool(hard.get("passed")) if isinstance(hard, dict) and "passed" in hard else None
    generated_at = str(data.get("generated_at") or "")
    parsed_time = _parse_time(generated_at)
    age_days = (
        round((now - parsed_time).total_seconds() / 86400.0, 1)
        if parsed_time is not None
        else None
    )
    issues: list[str] = []
    if parsed_time is None:
        issues.append("missing_or_invalid_generated_at")
    freshness = "unknown"
    if age_days is not None:
        if age_days > max_age_days:
            freshness = "stale"
            issues.append(f"stale_baseline:{age_days}>{max_age_days}")
        else:
            freshness = "fresh"
    samples = int(
        data.get("samples")
        or data.get("rooms_completed")
        or len(details)
        or 0
    )
    sample_status = "ok" if samples >= min_samples else "below_min"
    if sample_status != "ok":
        issues.append(f"below_min_samples:{samples}<{min_samples}")
    mock = bool(data.get("mock")) or str(data.get("provider") or "") == "mock"
    if mock:
        issues.append("mock_baseline")
    if hard_pass is False:
        issues.append("hard_gate_failed")
    thresholds: dict[str, Any] = {}
    if kind == "story":
        config = get_tier_config(tier) if tier else {}
        tier_thresholds = config.get("thresholds") if isinstance(config, dict) else {}
        for key, (metric, direction) in STORY_THRESHOLD_METRICS.items():
            if key not in tier_thresholds:
                continue
            current = tier_thresholds[key]
            values, source = _metric_values(details, metric, summary=summary)
            thresholds[key] = _threshold_entry(
                metric,
                direction=direction,
                current_threshold=current,
                values=values,
                source=source,
                summary_value=summary.get(metric),
                sigma_multiplier=sigma_multiplier,
            )
    else:
        rules = AGENT_COMPARE_RULES.get(tier) or {}
        for direction in ("drop", "increase"):
            for metric, (current, _reason) in (rules.get(direction) or {}).items():
                values, source = _metric_values(details, metric, summary=summary)
                thresholds[metric] = _threshold_entry(
                    metric,
                    direction=direction,
                    current_threshold=current,
                    values=values,
                    source=source,
                    summary_value=summary.get(metric),
                    sigma_multiplier=sigma_multiplier,
                )
    base.update(
        {
            "kind": kind,
            "tier": tier,
            "model": str(data.get("model") or ""),
            "provider": str(data.get("provider") or ""),
            "generated_at": generated_at,
            "age_days": age_days,
            "freshness": freshness,
            "samples": samples,
            "sample_status": sample_status,
            "mock": mock,
            "hard_pass": hard_pass,
            "experiment": bool(data.get("experiment")),
            "issues": issues,
            "thresholds": thresholds,
        }
    )
    return base


def calibrate_baselines(
    *,
    baseline_dir: Path | None = None,
    now: datetime | None = None,
    files: list[Path] | None = None,
) -> dict[str, Any]:
    directory = Path(baseline_dir or DEFAULT_DIR)
    paths = (
        [Path(item) if Path(item).is_absolute() else directory / item for item in files]
        if files
        else [directory / name for name in (*STORY_FILES, *AGENT_FILES)]
    )
    max_age_days = int(
        getattr(settings, "flywheel_baseline_max_age_days", 60) or 60
    )
    min_samples = int(
        getattr(settings, "flywheel_baseline_min_samples", 4) or 4
    )
    sigma_multiplier = float(
        getattr(settings, "flywheel_calibration_sigma_multiplier", 1.5) or 1.5
    )
    current_time = _now_utc(now)
    rows = [
        _evaluate_file(
            path,
            now=current_time,
            max_age_days=max_age_days,
            min_samples=min_samples,
            sigma_multiplier=sigma_multiplier,
        )
        for path in paths
    ]
    loaded = [row for row in rows if row["exists"] and not any(
        str(item).startswith("baseline_invalid") for item in row["issues"]
    )]
    threshold_reviews = [
        {
            "baseline": row["name"],
            "tier": row["tier"],
            "threshold_key": key,
            "metric": entry["metric"],
            "current_threshold": entry["current_threshold"],
            "suggested_threshold": entry["suggested_threshold"],
            "std": entry["std"],
            "sample_count": entry["sample_count"],
        }
        for row in loaded
        for key, entry in (row.get("thresholds") or {}).items()
        if entry.get("review_recommended")
    ]
    summary = {
        "total": len(rows),
        "loaded": len(loaded),
        "missing": sum(
            1 for row in rows if "baseline_missing" in row["issues"]
        ),
        "invalid": sum(
            1
            for row in rows
            if any(str(item).startswith("baseline_invalid") for item in row["issues"])
        ),
        "fresh": sum(1 for row in loaded if row["freshness"] == "fresh"),
        "stale": sum(1 for row in loaded if row["freshness"] == "stale"),
        "below_min_samples": sum(
            1 for row in loaded if row["sample_status"] == "below_min"
        ),
        "mock": sum(1 for row in loaded if row["mock"]),
        "hard_gate_failed": sum(1 for row in loaded if row["hard_pass"] is False),
        "threshold_review_count": len(threshold_reviews),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": current_time.isoformat(timespec="seconds"),
        "baseline_dir": str(directory),
        "settings": {
            "max_age_days": max_age_days,
            "min_samples": min_samples,
            "sigma_multiplier": sigma_multiplier,
        },
        "summary": summary,
        "baselines": rows,
        "threshold_reviews": threshold_reviews,
    }
