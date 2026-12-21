#!/usr/bin/env python3
"""从现有四档故事真实房间基线派生两条拆分飞轮基线。

- 故事生成 Agent（story_agent）：只保留开局前生成质量指标；
- 对局主持 Agent（host_agent）：只保留开局后交互体验指标。

本脚本只做读取与基线派生，不调用模型；基线来源是当前已固化的
`data/golden/flywheel/v4_story_*.json`（真实 deepseek-flash 房间）。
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

from app.domain.story_flywheel import (  # noqa: E402
    host_interaction_flywheel,
    story_generation_flywheel,
)

DEFAULT_INPUTS = (
    ROOT / "data" / "golden" / "flywheel" / "v4_story_30.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_45.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_60.json",
    ROOT / "data" / "golden" / "flywheel" / "v4_story_long.json",
)
DEFAULT_OUT_DIR = ROOT / "data" / "golden" / "flywheel"

# 聚合时按房间数加权平均的比例/分数型指标；其他计数字段求和。
RATE_FIELDS = (
    "story_depth_profile_complete_rate",
    "story_desire_conflict_coverage",
    "story_scene_plan_coverage",
    "foreshadowing_unresolved_rate",
    "completion_rate",
    "ending_rate",
    "required_fact_recall_avg",
    "clue_source_visibility_avg",
    "core_clue_acquisition_rate",
    "conclusion_formation_rate",
    "evidence_independence_rate",
    "reasoning_hit_rate",
    "anchor_hit_rate",
    "rag_used_rate",
    "avg_action_latency_ms",
)
BOOL_FIELDS = ("story_planning_consistency_ok", "story_review_ok")
COUNT_FIELDS = (
    "story_event_graph_orphans",
    "story_planning_consistency_errors",
    "story_planning_rolling_waves",
    "story_review_error_count",
    "story_review_warning_count",
    "story_review_revision_count",
    "foreshadowing_total",
    "foreshadowing_paid",
    "foreshadowing_overdue",
    "narrative_misleading_clues",
    "narrative_npc_relation_edges",
    "narrative_ending_theme_axis_count",
    "extra_turns",
    "llm_errors",
    "llm_fallbacks",
    "contradictions",
    "validation_blocked",
    "flagged_turns",
    "guide_stuck_turns",
    "replan_turns",
    "plan_retries",
    "tool_failures",
    "checks_missing_state",
    "unlinked_effects",
    "secret_leaks",
    "secret_line_leaks",
    "node_leaks",
    "ending_leaks",
    "dm_leaks",
    "rag_hits",
    "rag_used",
    "turns",
)


def _weighted(values: list[tuple[float, float]]) -> float | None:
    """values 为 (值, 权重) 列表，按房间数加权平均。"""
    if not values:
        return None
    total_weight = sum(weight for _, weight in values)
    if total_weight <= 0:
        return None
    return sum(float(value) * weight for value, weight in values) / total_weight


def aggregate_tier_summaries(
    tiers: list[dict[str, Any]],
) -> tuple[dict[str, Any], int]:
    rooms = sum(int(item.get("summary", {}).get("rooms") or 0) for item in tiers) or len(tiers)
    summaries = [
        (item.get("summary") or {}, max(1, int((item.get("summary") or {}).get("rooms") or 1)))
        for item in tiers
    ]
    result: dict[str, Any] = {"rooms": rooms}
    for field in RATE_FIELDS:
        values = [
            (float(summary[field]), weight)
            for summary, weight in summaries
            if isinstance(summary.get(field), (int, float))
            and not isinstance(summary.get(field), bool)
        ]
        if values:
            avg = _weighted(values)
            result[field] = round(float(avg), 3) if avg is not None else None
    for field in COUNT_FIELDS:
        values = [summary.get(field) for summary, _ in summaries if field in summary]
        if values:
            result[field] = sum(int(value or 0) for value in values)
    for field in BOOL_FIELDS:
        values = [summary.get(field) for summary, _ in summaries if field in summary]
        if values:
            result[field] = all(bool(value) for value in values)
    # 四档基线的 collaboration_score_avg 只作摘要参考，不混入生成分。
    collab_scores = [
        (float((summary.get("collaboration") or {}).get("collaboration_score_avg")), weight)
        for summary, weight in summaries
        if isinstance((summary.get("collaboration") or {}).get("collaboration_score_avg"), (int, float))
    ]
    if collab_scores:
        result["collaboration"] = {
            "collaboration_score_avg": round(float(_weighted(collab_scores) or 0), 3)
        }
    return result, rooms


def _experiment(
    tier_paths: list[Path],
    samples: int,
    tiers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from app.application.flywheel_service import experiment_metadata

    meta = experiment_metadata(samples=samples)
    first = tiers[0] if tiers else {}
    if isinstance(first.get("experiment"), dict):
        source_exp = first["experiment"]
        for key in (
            "story_generation_model",
            "story_generation_prompt_version",
            "host_agent_model",
            "host_agent_prompt_version",
        ):
            if source_exp.get(key):
                meta[key] = source_exp[key]
    if first.get("provider"):
        meta["provider"] = first["provider"]
    if first.get("model"):
        meta["model"] = first["model"]
    if first.get("effort"):
        meta["effort"] = first["effort"]
    meta.update(
        {
            "branch": "derived-from-story-tier-reports",
            "dirty": False,
            "baseline_path": "",
            "sources": [str(path.relative_to(ROOT)) for path in tier_paths],
        }
    )
    return meta


def _baseline_origin(inputs: tuple[Path, ...]) -> str:
    names = [path.name for path in inputs]
    if names and all(name.startswith("v4_story_") for name in names):
        return "derived_from_v4_story_tiers"
    return "refreshed_from_fresh_real_rooms"


def build_baselines(inputs: tuple[Path, ...]) -> tuple[dict[str, Any], dict[str, Any]]:
    inputs = tuple(Path(path).resolve() for path in inputs)
    tiers = [json.loads(path.read_text(encoding="utf-8")) for path in inputs]
    aggregate, rooms = aggregate_tier_summaries(tiers)
    origin = _baseline_origin(inputs)
    story_report = story_generation_flywheel(aggregate)
    host_report = host_interaction_flywheel(aggregate)
    story_summary = {
        **story_report["metrics"],
        "samples": rooms,
        "score": story_report["score"],
        "score_avg": story_report["score"],
    }
    host_summary = {
        **host_report["metrics"],
        "samples": rooms,
        "leaks_total": host_report["leaks_total"],
        "score": host_report["score"],
        "score_avg": host_report["score"],
    }
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    story_baseline = {
        "generated_at": now,
        "agent_type": "story_agent",
        "scope": "story_generation",
        "label": "故事生成 Agent",
        "mock": False,
        "provider": "openai_compatible",
        "model": "deepseek-flash",
        "effort": "low",
        "samples": rooms,
        "baseline_origin": origin,
        "sources": [
            {"path": str(path.relative_to(ROOT)), "tier": path.stem}
            for path in inputs
        ],
        "summary": story_summary,
        "hard_pass": story_report["hard_pass"],
        "promotion": {
            "decision": "promote",
            "recommendation": "promote",
            "rollback_recommended": False,
            "agent_type": "story_agent",
            "hard_pass": story_report["hard_pass"]["passed"],
            "reasons": ["拆分后首版基线：派生自当前四档真实房间基线"],
            "score": story_report["score"],
            "baseline_score": None,
        },
        "experiment": _experiment(list(inputs), rooms, tiers),
    }
    host_baseline = {
        "generated_at": now,
        "agent_type": "host_agent",
        "scope": "host_interaction",
        "label": "对局主持 Agent（KP/DM/GM）",
        "mock": False,
        "provider": "openai_compatible",
        "model": "deepseek-flash",
        "effort": "low",
        "samples": rooms,
        "baseline_origin": origin,
        "sources": [
            {"path": str(path.relative_to(ROOT)), "tier": path.stem}
            for path in inputs
        ],
        "summary": host_summary,
        "hard_pass": host_report["hard_pass"],
        "promotion": {
            "decision": "promote",
            "recommendation": "promote",
            "rollback_recommended": False,
            "agent_type": "host_agent",
            "hard_pass": host_report["hard_pass"]["passed"],
            "reasons": ["拆分后首版基线：派生自当前四档真实房间基线"],
            "score": host_report["score"],
            "baseline_score": None,
        },
        "experiment": _experiment(list(inputs), rooms, tiers),
    }
    return story_baseline, host_baseline


def main(argv: list[str] | None = None) -> int:
    from app.domain.story_flywheel import agent_promotion_decision

    parser = argparse.ArgumentParser(description="派生故事生成/主持拆分飞轮基线")
    parser.add_argument(
        "--input",
        action="append",
        default=None,
        help="四档故事基线 JSON；默认 data/golden/flywheel/v4_story_*.json",
    )
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="输出目录（生成 agent_story.json / agent_host.json）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印不写文件")
    args = parser.parse_args(argv)
    inputs = (
        tuple(Path(item).resolve() for item in args.input)
        if args.input
        else DEFAULT_INPUTS
    )
    story_baseline, host_baseline = build_baselines(inputs)
    out_dir = Path(args.out_dir)
    payloads = {
        "agent_story.json": story_baseline,
        "agent_host.json": host_baseline,
    }
    decisions: dict[str, Any] = {}
    for name, payload in payloads.items():
        existing: dict[str, Any] | None = None
        path = out_dir / name
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                existing = None
        decision = agent_promotion_decision(
            payload, existing, str(payload.get("agent_type") or "")
        )
        payload["promotion"] = decision
        decisions[name] = {
            "decision": decision.get("decision"),
            "recommendation": decision.get("recommendation"),
            "rollback_recommended": decision.get("rollback_recommended"),
            "score": decision.get("score"),
            "baseline_score": decision.get("baseline_score"),
            "reasons": decision.get("reasons"),
        }
    if not args.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, payload in payloads.items():
            decision = payload["promotion"]
            target = (
                out_dir / name
                if decision.get("decision") == "promote"
                else out_dir / name.replace(".json", "_rejected.json")
            )
            target.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    print(
        json.dumps(
            {
                "summaries": {
                    name: data["summary"] for name, data in payloads.items()
                },
                "decisions": decisions,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return (
        0
        if all(
            item.get("decision") == "promote" for item in decisions.values()
        )
        else 5
    )


if __name__ == "__main__":
    raise SystemExit(main())
