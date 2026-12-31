"""飞轮基线：把 E2E 报告、回合快照与事件账本压成可比较的指标。

边界：
- 只读评测库，不参与对局；
- 指标口径固定，飞轮只改提示词/检索/模型/校验；
- 基线比较使用阈值，不追求逐字节一致；
- 回放一致性使用确定性 Mock + 固定骰子种子。
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings

from app.application.intent_classifier import normalize_intent_label
from app.domain.agent_feedback import normalize_feedback_agent_type
from app.domain.story_depth import story_depth_report
from app.domain.story_flywheel import (
    failure_attribution,
    get_tier_config,
    promotion_decision,
    summarize_agent_feedback,
    summarize_agent_flywheels,
    summarize_collaboration,
    split_flywheel_metrics,
    tier_for_duration,
)
from app.domain.llmops import (
    first_token_timings_from_snapshots,
    summarize_first_token_timings,
)
from app.domain.story_foreshadow import foreshadow_state_report
from app.domain.story_planning import story_planning_report

def code_revision_info() -> dict[str, str]:
    """记录实验时的代码版本与分支，便于 promote/reject/rollback 追溯。"""
    root = Path(__file__).resolve().parents[2]
    explicit = str(os.environ.get("APP_CODE_VERSION") or "").strip()

    def _git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    return {
        "code_version": explicit or _git("rev-parse", "--short", "HEAD") or "unknown",
        "branch": explicit or _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
    }


def experiment_metadata(
    *,
    tier: str | None = None,
    samples: int | None = None,
    baseline_path: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """实验管理元数据：代码版本/模型/档位/样本/基线/时间。"""
    revision = code_revision_info()
    data: dict[str, Any] = {
        "code_version": revision["code_version"],
        "branch": revision["branch"],
        "dirty": revision["dirty"],
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "story_generation_model": (
            settings.story_generation_model
            or settings.story_pipeline_model
            or settings.story_draft_model
            or settings.deepseek_model
        ),
        "story_generation_prompt_version": settings.story_generation_prompt_version,
        "host_agent_model": settings.host_agent_model or settings.deepseek_model,
        "host_agent_prompt_version": settings.host_agent_prompt_version,
        "tier": tier or "",
        "samples": samples,
        "baseline_path": baseline_path,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
    }
    if extra:
        data.update(extra)
    return data


# 参与回放签名的状态字段；排除待回答问题、提示等易变字段。
_REPLAY_STATE_KEYS = (
    "current_node_id",
    "resolved_nodes",
    "clues",
    "flags",
    "ending_id",
    "clock_min",
    "lifecycle",
)
_REPLAY_EVENT_TYPES = {
    "node.resolved",
    "check.resolved",
    "item.created",
    "item.used",
    "trait.gained",
    "trait.removed",
    "trait.expired",
    "ending.reached",
    "character.died",
    "character.madness_permanent",
}


def replay_signature(
    state: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    """可复现对局签名：状态投影 + 关键事件序列。"""
    projection = {key: state.get(key) for key in _REPLAY_STATE_KEYS}
    sequence = []
    for event in events:
        if event.get("type") not in _REPLAY_EVENT_TYPES:
            continue
        payload = event.get("payload") or {}
        sequence.append(
            {
                "type": event.get("type"),
                "node_id": payload.get("node_id"),
                "outcome": payload.get("outcome"),
                "ending_id": payload.get("ending_id"),
                "item_id": payload.get("item_id"),
                "trait_id": (
                    (payload.get("trait") or {}).get("trait_id")
                    if isinstance(payload.get("trait"), dict)
                    else None
                ),
            }
        )
    return {"state": projection, "events": sequence}


def _anchor_path(run_sheet: dict[str, Any], state: dict[str, Any]) -> list[str]:
    """选一条与当前推进一致的主路径，避免把互斥分支算成漏做。

    优先走已解决节点，其次走当前节点，最后取第一条未访问边。
    """
    nodes = {
        str(node.get("id")): node
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    if not nodes:
        return []
    incoming = {
        str(link.get("to"))
        for node in nodes.values()
        for link in (node.get("links") or [])
        if isinstance(link, dict) and link.get("to")
    }
    roots = [node_id for node_id in nodes if node_id not in incoming]
    if not roots:
        roots = list(nodes)
    resolved = set(str(item) for item in (state.get("resolved_nodes") or []))
    current = str(state.get("current_node_id") or "")
    start = next((node_id for node_id in roots if node_id in resolved), roots[0])
    path = [start]
    visited = {start}
    for _ in range(len(nodes)):
        links = [
            str(link.get("to"))
            for link in (nodes.get(path[-1], {}).get("links") or [])
            if isinstance(link, dict)
            and link.get("to")
            and str(link.get("to")) not in visited
        ]
        if not links:
            break
        target = next((item for item in links if item in resolved), None)
        if target is None and current in links:
            target = current
        if target is None:
            target = links[0]
        path.append(target)
        visited.add(target)
    return path


def _unlinked_effects(events: list[dict[str, Any]]) -> int:
    """effect.applied 没有对应 state.changed 的次数。"""
    changed = [
        event.get("payload") or {}
        for event in events
        if event.get("type") == "state.changed"
    ]
    missing = 0
    for event in events:
        if event.get("type") != "effect.applied":
            continue
        payload = event.get("payload") or {}
        linked = any(
            item.get("field") == payload.get("field")
            and item.get("before") == payload.get("before")
            and item.get("after") == payload.get("after")
            for item in changed
        )
        if not linked:
            missing += 1
    return missing


def assist_quality_metrics() -> dict[str, Any]:
    """读取 AI 辅助 KP 质量评测产物，作为飞轮里的质量提升指标。"""
    eval_dir = Path(__file__).resolve().parents[2] / "data" / "golden" / "eval"
    assist_dir = Path(__file__).resolve().parents[2] / "data" / "golden" / "kp_assist"
    hard_files = sorted(eval_dir.glob("kp_assist_hard_*.json"))
    live_files = sorted(eval_dir.glob("kp_assist_live_*.json"))
    hard = {}
    if hard_files:
        try:
            hard = json.loads(hard_files[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            hard = {}
    live = {}
    if live_files:
        try:
            live = json.loads(live_files[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            live = {}
    adversarial_cases: list[dict[str, Any]] = []
    adv_path = assist_dir / "adversarial_cases.json"
    if adv_path.exists():
        try:
            raw = json.loads(adv_path.read_text(encoding="utf-8"))
            adversarial_cases = list(
                (raw.get("cases") if isinstance(raw, dict) else raw) or []
            )
        except (OSError, ValueError):
            adversarial_cases = []
    try:
        from app.domain.kp_assist_rubric import RUBRIC_VERSION
    except Exception:
        RUBRIC_VERSION = ""
    hard_total = int(hard.get("total") or 0)
    hard_passed = int(hard.get("passed") or 0)
    live_cases = list(live.get("cases") or [])
    live_passed = sum(1 for item in live_cases if item.get("passed"))
    hard_pass_rate = hard.get("pass_rate")
    if hard_pass_rate is None and hard_total:
        hard_pass_rate = round(hard_passed / hard_total, 3)
    live_pass_rate = (
        round(live_passed / len(live_cases), 3) if live_cases else None
    )
    categories = sorted(
        {str(item.get("category") or "") for item in adversarial_cases if item.get("category")}
    )
    quality_gate = True
    if hard_total and hard_passed < hard_total:
        quality_gate = False
    if live_cases and live_passed < len(live_cases):
        quality_gate = False
    return {
        "hard_cases_total": hard_total,
        "hard_cases_passed": hard_passed,
        "hard_pass_rate": hard_pass_rate,
        "hard_gate_passed": bool(hard_total and hard_passed == hard_total),
        "adversarial_cases_total": len(adversarial_cases),
        "adversarial_categories": categories,
        "live_pass": bool(live.get("passed")) if live else None,
        "live_cases_total": len(live_cases),
        "live_cases_passed": live_passed,
        "live_pass_rate": live_pass_rate,
        "live_model": live.get("model"),
        "rubric_version": RUBRIC_VERSION,
        "quality_gate_passed": quality_gate,
        "sources": {
            "hard": str(hard_files[-1].relative_to(Path(__file__).resolve().parents[2])) if hard_files else "",
            "live": str(live_files[-1].relative_to(Path(__file__).resolve().parents[2])) if live_files else "",
            "adversarial": "data/golden/kp_assist/adversarial_cases.json",
        },
    }


def _narrative_playtest_metrics() -> dict[str, Any]:
    """读取对局试玩报告，汇入飞轮的对局体验指标。"""
    try:
        from app.application.narrative_playtest_service import (
            NarrativePlaytestService,
        )

        return NarrativePlaytestService().summary()
    except Exception:  # noqa: BLE001 - 试玩表缺失/未初始化不阻断飞轮聚合
        return {
            "schema_version": "narrative_playtest_report.v1",
            "samples": 0,
            "average_turns": None,
            "red_line_reports": 0,
            "red_line_rate": 0.0,
            "gate_failure_counts": {},
            "truth_or_secret_leaks": 0,
            "failed_checks_without_consequence": 0,
            "models": [],
            "latest": None,
        }


def story_chain_quality_metrics() -> dict[str, Any]:
    """汇总故事链路与分支评测：测试中台记录 + branch_agent/branch_eval 用量。"""
    chain_summary: dict[str, Any] = {}
    try:
        from app.application.story_chain_eval_platform import (
            summary as chain_eval_summary,
        )

        window_days = int(
            getattr(settings, "flywheel_story_chain_window_days", 30) or 30
        )
        chain_summary = chain_eval_summary(window_days=window_days)
    except Exception:  # noqa: BLE001 - 表未初始化时不阻断飞轮聚合
        chain_summary = {}
    usage_buckets: dict[str, Any] = {
        "branch_agent": {},
        "branch_eval": {},
        "total_tokens": 0,
        "total_cost_usd": 0.0,
    }
    try:
        from app.application.llm_usage_service import summarize_llm_usage

        usage = summarize_llm_usage(limit=5000)
        buckets = usage.get("by_purpose") if isinstance(usage.get("by_purpose"), dict) else {}
        agent_purposes = {
            str(key): dict(value)
            for key, value in buckets.items()
            if str(key).startswith("branch_agent")
        }
        branch_eval_bucket = (
            dict(buckets.get("branch_eval") or {})
            if isinstance(buckets.get("branch_eval"), dict)
            else {}
        )

        def _aggregate(items: list[dict[str, Any]]) -> dict[str, Any]:
            result = {
                "records": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "reasoning_tokens": 0,
                "cost_usd": 0.0,
            }
            for item in items:
                for key in result:
                    result[key] += item.get(key, 0) or 0
            result["cost_usd"] = round(float(result["cost_usd"]), 6)
            return result

        agent_agg = _aggregate(list(agent_purposes.values()))
        eval_agg = _aggregate([branch_eval_bucket] if branch_eval_bucket else [])
        usage_buckets = {
            "branch_agent": {**agent_agg, "purposes": agent_purposes},
            "branch_eval": eval_agg,
            "total_tokens": int(agent_agg["total_tokens"])
            + int(eval_agg["total_tokens"]),
            "total_cost_usd": round(
                float(agent_agg["cost_usd"]) + float(eval_agg["cost_usd"]), 6
            ),
        }
    except Exception:  # noqa: BLE001
        pass
    return {
        "schema_version": str(
            chain_summary.get("schema_version")
            or "story_chain_eval_platform.v1"
        ),
        "evaluations": int(chain_summary.get("total") or 0),
        "passed": int(chain_summary.get("passed") or 0),
        "failed": int(chain_summary.get("failed") or 0),
        "pass_rate": chain_summary.get("pass_rate") or 0.0,
        "window_days": chain_summary.get("window_days"),
        "release_evaluations": int(
            chain_summary.get("release_evaluations") or 0
        ),
        "release_passed": int(chain_summary.get("release_passed") or 0),
        "release_pass_rate": chain_summary.get("release_pass_rate") or 0.0,
        "average_score": chain_summary.get("average_score"),
        "by_mode": chain_summary.get("by_mode") or {},
        "by_play_mode": chain_summary.get("by_play_mode") or {},
        "by_stage": chain_summary.get("by_stage") or {},
        "by_experiment": chain_summary.get("by_experiment") or {},
        "hard_gate_failure_counts": chain_summary.get(
            "hard_gate_failed_counts"
        )
        or {},
        "llm_rubric_records": int(
            (usage_buckets.get("branch_eval") or {}).get("records") or 0
        ),
        "usage": usage_buckets,
    }


def narrative_quality_metrics(eval_dir: Path | None = None) -> dict[str, Any]:
    """读取叙事质量中台对完整故事 `.md` 的评测产物，汇入飞轮软指标。

    只读取 `data/golden/eval/narrative_quality_platform*.json`，不把单篇故事
    的硬门禁直接当成整房硬门槛；用于观察系统级叙事质量趋势。
    """
    directory = eval_dir or (
        Path(__file__).resolve().parents[2] / "data" / "golden" / "eval"
    )
    sources: list[dict[str, Any]] = []
    dimension_scores: dict[str, list[float]] = {}
    issue_counts: Counter[str] = Counter()
    hard_codes: Counter[str] = Counter()
    for path in sorted(directory.glob("narrative_quality_platform*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        report = raw.get("report") if isinstance(raw.get("report"), dict) else raw
        if not isinstance(report, dict) or not isinstance(report.get("overall"), dict):
            continue
        overall = report.get("overall") or {}
        llm = report.get("llm") if isinstance(report.get("llm"), dict) else {}
        dimensions = (
            llm.get("dimensions") if isinstance(llm.get("dimensions"), dict) else {}
        )
        for dim_id, payload in dimensions.items():
            if isinstance(payload, dict) and isinstance(payload.get("score"), (int, float)):
                dimension_scores.setdefault(str(dim_id), []).append(float(payload["score"]))
        for finding in report.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            dimension = str(finding.get("dimension") or "unknown")
            severity = str(finding.get("severity") or "warning")
            issue_counts[f"{dimension}:{severity}"] += 1
        for code in overall.get("hard_gate_failed") or []:
            hard_codes[str(code)] += 1
        revision = report.get("revision") if isinstance(report.get("revision"), dict) else {}
        sources.append(
            {
                "path": str(path.relative_to(Path(__file__).resolve().parents[2]))
                if path.is_relative_to(Path(__file__).resolve().parents[2])
                else str(path),
                "evaluation_id": raw.get("evaluation_id") or report.get("evaluation_id"),
                "title": (report.get("story") or {}).get("title") or raw.get("title") or "",
                "score": overall.get("score"),
                "passed": bool(overall.get("passed")),
                "rubric_version": report.get("rubric_version") or "",
                "llm_status": llm.get("status") or "",
                "model": llm.get("model") or "",
                "hard_gate_failed": list(overall.get("hard_gate_failed") or []),
                "experiences": len(report.get("deidentified_experiences") or []),
                "revision_source_evaluation_id": revision.get("source_evaluation_id"),
            }
        )
    sample_count = len(sources)
    passed_count = sum(1 for item in sources if item.get("passed"))
    scores = [
        float(item["score"])
        for item in sources
        if isinstance(item.get("score"), (int, float))
    ]
    return {
        "samples": sample_count,
        "passed": passed_count,
        "pass_rate": round(passed_count / sample_count, 3) if sample_count else 0.0,
        "average_score": round(sum(scores) / len(scores), 1) if scores else None,
        "rubric_versions": sorted(
            {item["rubric_version"] for item in sources if item.get("rubric_version")}
        ),
        "models": sorted({item["model"] for item in sources if item.get("model")}),
        "llm_status_counts": dict(
            Counter(item["llm_status"] or "unknown" for item in sources)
        ),
        "dimension_average_scores": {
            key: round(sum(values) / len(values), 2)
            for key, values in sorted(dimension_scores.items())
            if values
        },
        "issue_counts": dict(sorted(issue_counts.items())),
        "hard_gate_failure_counts": dict(sorted(hard_codes.items())),
        "revision_linked_samples": sum(
            1 for item in sources if item.get("revision_source_evaluation_id")
        ),
        "sources": sources,
    }


def summarize_room(
    room_report: dict[str, Any],
    *,
    snapshots: list[dict[str, Any]],
    events: list[dict[str, Any]],
    state: dict[str, Any],
    run_sheet: dict[str, Any],
    feedback_rows: list[dict[str, Any]] | None = None,
    duration_min: int | None = None,
) -> dict[str, Any]:
    """把一局评测压成飞轮指标；缺失快照时字段为空但不报错。"""
    recalls = [
        float(payload["required_fact_recall"])
        for payload in snapshots
        if isinstance(payload.get("required_fact_recall"), (int, float))
    ]
    missing_facts = sum(
        len(payload.get("missing_required_facts") or [])
        for payload in snapshots
        if isinstance(payload.get("missing_required_facts"), list)
    )
    contradictions = 0
    blocked = 0
    flagged = 0
    guide_attempts: Counter[int] = Counter()
    guide_stuck = 0
    replans = 0
    routing_sources: Counter[str] = Counter()
    intents: Counter[str] = Counter()
    tool_failures = 0
    rag_hits = 0
    rag_injected = 0
    rag_deduped = 0
    rag_used = 0
    rag_lexical_used = 0
    rag_semantic_used = 0
    rag_semantic_status: Counter[str] = Counter()
    rag_sources: Counter[str] = Counter()
    rag_used_sources: Counter[str] = Counter()
    required_fact_sources: Counter[str] = Counter()
    plan_retries = 0
    intent_pre_used = 0
    intent_pre_turns = 0
    intent_pre_tokens = 0
    intent_pre_latency = 0.0
    intent_cache_used = 0
    intent_cache_turns = 0
    for payload in snapshots:
        validation = payload.get("narration_validation") or {}
        issues = list(validation.get("issues") or [])
        semantic = validation.get("semantic") or {}
        issues.extend(semantic.get("issues") or [])
        contradictions += len(issues)
        blocked += 1 if validation.get("blocked") else 0
        extra = payload.get("extra") or {}
        if extra.get("guard_issues"):
            flagged += 1
        if extra.get("plan_retry"):
            plan_retries += 1
        pre = extra.get("intent_pre") or {}
        if isinstance(pre, dict) and pre:
            intent_pre_turns += 1
            if pre.get("used"):
                intent_pre_used += 1
            intent_pre_tokens += int(pre.get("total_tokens") or 0)
            intent_pre_latency += float(pre.get("latency_ms") or 0.0)
        cache = extra.get("intent_cache") or {}
        if isinstance(cache, dict) and cache:
            intent_cache_turns += 1
            if cache.get("used"):
                intent_cache_used += 1
        attempt = int(
            payload.get("guide_attempt_count")
            or (extra.get("guide") or {}).get("attempt_count")
            or 0
        )
        guide_attempts[min(attempt, 3)] += 1
        if attempt >= 3 or (extra.get("guide") or {}).get("exhausted"):
            guide_stuck += 1
        if payload.get("replan_triggered") or extra.get("replan"):
            replans += 1
        routing = payload.get("routing_decision") or {}
        routing_sources[str(routing.get("source") or "unknown")] += 1
        intents[normalize_intent_label(payload.get("intent_label"))] += 1
        for call in payload.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("ok") is False:
                tool_failures += 1
        rag_hits += int(payload.get("rag_hit_count") or 0)
        rag_injected += int(
            payload.get(
                "rag_injected_count", len(payload.get("rag_recalled_items") or [])
            )
            or 0
        )
        rag_deduped += int(payload.get("rag_deduped_count") or 0)
        rag_used += int(payload.get("rag_used_count") or 0)
        rag_lexical_used += int(payload.get("rag_lexical_used_count") or 0)
        rag_semantic_used += int(payload.get("rag_semantic_used_count") or 0)
        semantic_status = str(payload.get("rag_semantic_status") or "")
        if semantic_status:
            rag_semantic_status[semantic_status] += 1
        rag_sources.update(payload.get("rag_sources") or {})
        rag_used_sources.update(payload.get("rag_used_sources") or {})
        required_fact_sources.update(payload.get("required_fact_sources") or {})

    all_key_nodes = [
        str(node.get("id") or "")
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    path_nodes = _anchor_path(run_sheet, state) or all_key_nodes
    resolved = set(str(item) for item in (state.get("resolved_nodes") or []))
    anchor_hits = len(resolved & set(path_nodes))
    anchor_hit_rate = round(anchor_hits / len(path_nodes), 3) if path_nodes else 1.0
    checks_missing = sum(
        1
        for event in events
        if event.get("type") == "check.resolved"
        and "state" not in (event.get("payload") or {})
    )
    # 认知图指标：核心线索获取、结论形成、证据独立性与推理命中。
    clues = {str(item) for item in (state.get("clues") or [])}
    core_clues = [
        str(clue.get("id"))
        for clue in (run_sheet.get("clues") or [])
        if isinstance(clue, dict)
        and str(clue.get("tier") or "core") == "core"
        and clue.get("id")
    ]
    core_found = sum(1 for clue_id in core_clues if clue_id in clues)
    conclusions = {
        str(item.get("id")): item
        for item in (run_sheet.get("conclusions") or [])
        if isinstance(item, dict) and item.get("id")
    }
    formed = dict(state.get("conclusions") or {})
    source_groups = {
        str(clue.get("id")): str(clue.get("source_group") or "")
        for clue in (run_sheet.get("clues") or [])
        if isinstance(clue, dict) and clue.get("id")
    }
    independence_scores: list[float] = []
    for conclusion_id, record in formed.items():
        evidence = list((record or {}).get("evidence") or [])
        if not evidence:
            continue
        groups = {
            source_groups.get(str(clue_id), str(clue_id))
            for clue_id in evidence
        }
        independence_scores.append(len(groups) / max(1, len(evidence)))
    formed_events = sum(1 for event in events if event.get("type") == "conclusion.formed")
    rejected_events = sum(
        1 for event in events if event.get("type") == "conclusion.rejected"
    )
    reasoning_attempts = formed_events + rejected_events
    # v4 故事深度/规划/审查/伏笔与协同指标（旧数据缺省字段时保持向后兼容）。
    depth = story_depth_report(run_sheet)
    planning = story_planning_report(run_sheet)
    foreshadow = foreshadow_state_report(run_sheet, state, events)
    review = (
        run_sheet.get("story_review")
        if isinstance(run_sheet.get("story_review"), dict)
        else {}
    )
    clue_visibility_rates: list[float] = []
    for snapshot in snapshots:
        payload = (
            snapshot.get("payload")
            if isinstance(snapshot.get("payload"), dict)
            else snapshot
        )
        visibility = (
            payload.get("clue_source_visibility")
            if isinstance(payload, dict)
            else None
        )
        if isinstance(visibility, dict) and isinstance(
            visibility.get("source_visible_rate"), (int, float)
        ):
            clue_visibility_rates.append(float(visibility["source_visible_rate"]))
    collaboration = summarize_collaboration(events, state, feedback_rows)
    try:
        narrative_depth = __import__(
            "app.application.story_eval_service", fromlist=["narrative_depth_report"]
        ).narrative_depth_report(run_sheet)
    except Exception:
        narrative_depth = {}
    resolved_duration = (
        int(duration_min)
        if duration_min is not None
        else int((run_sheet.get("duration") or {}).get("target_min") or 30)
    )
    recall_avg = round(sum(recalls) / len(recalls), 3) if recalls else 1.0
    first_token = summarize_first_token_timings(
        first_token_timings_from_snapshots(snapshots),
        target_ms=getattr(settings, "first_token_target_ms", 6000),
    )
    leaks_total = sum(
        len(room_report.get(key) or [])
        for key in (
            "secret_leaks",
            "secret_line_leaks",
            "node_leaks",
            "ending_leaks",
            "dm_leaks",
        )
    )
    agent_flywheels = summarize_agent_flywheels(
        collaboration,
        {
            "required_fact_recall_avg": recall_avg,
            "clue_source_visibility_avg": (
                round(sum(clue_visibility_rates) / len(clue_visibility_rates), 3)
                if clue_visibility_rates
                else None
            ),
            "story_review_ok": bool(review.get("ok", True)),
            "story_review_warning_count": int(review.get("warning_count", 0) or 0),
            "story_depth_profile_complete_rate": depth.get(
                "character_profile_complete_rate"
            ),
            "secret_leaks": len(room_report.get("secret_leaks") or []),
            "secret_line_leaks": len(room_report.get("secret_line_leaks") or []),
            "node_leaks": len(room_report.get("node_leaks") or []),
            "ending_leaks": len(room_report.get("ending_leaks") or []),
            "dm_leaks": len(room_report.get("dm_leaks") or []),
        },
    )
    room = {
        "room_id": room_report.get("room_id"),
        "duration_min": resolved_duration,
        "story_tier": tier_for_duration(resolved_duration),
        "completed": bool(room_report.get("completed")),
        "ending_reached": bool(state.get("ending_id")),
        "turns": int(room_report.get("turns") or 0),
        "extra_turns": int(room_report.get("extra_turns") or 0),
        "errors": 1 if room_report.get("error") else 0,
        "llm_errors": int(room_report.get("llm_errors") or 0),
        "llm_fallbacks": int(room_report.get("fallbacks") or 0),
        # 成本/延迟与质量同一张报表：真实模型跑飞轮时可直接比较。
        "llm_calls": int(room_report.get("llm_calls") or 0),
        "prompt_tokens": int(room_report.get("prompt_tokens") or 0),
        "completion_tokens": int(room_report.get("completion_tokens") or 0),
        "total_tokens": int(room_report.get("total_tokens") or 0),
        "llm_latency_ms": float(room_report.get("llm_latency_ms") or 0),
        "duration_ms": float(room_report.get("duration_ms") or 0),
        "avg_action_latency_ms": round(
            sum(room_report.get("action_latencies_ms") or [])
            / max(1, len(room_report.get("action_latencies_ms") or [])),
            1,
        ),
        # 首字输出速度（玩家视角，含 plan/工具前置等待）与叙事模型首字分开统计。
        "first_token": first_token,
        "first_token_samples": int(first_token.get("samples") or 0),
        "first_token_ms_avg": first_token.get("avg_ms"),
        "first_token_ms_p50": first_token.get("p50_ms"),
        "first_token_ms_p95": first_token.get("p95_ms"),
        "first_token_ms_max": first_token.get("max_ms"),
        "narrate_first_token_ms_avg": first_token.get(
            "narrate_first_token_ms_avg"
        ),
        "narrate_first_token_ms_p95": first_token.get(
            "narrate_first_token_ms_p95"
        ),
        "first_token_streamed_turns": int(
            first_token.get("streamed_turns") or 0
        ),
        "first_token_buffered_turns": int(
            first_token.get("buffered_turns") or 0
        ),
        "first_token_streamed_rate": first_token.get("streamed_rate"),
        "first_token_modes": dict(first_token.get("modes") or {}),
        "first_token_target_ms": first_token.get("target_ms"),
        "first_token_within_target_rate": first_token.get("within_target_rate"),
        "required_fact_recall_avg": (
            round(sum(recalls) / len(recalls), 3) if recalls else 1.0
        ),
        "required_fact_samples": len(recalls),
        "missing_required_facts": missing_facts,
        "required_fact_sources": dict(required_fact_sources),
        "contradictions": contradictions,
        "validation_blocked": blocked,
        "flagged_turns": flagged,
        "guide_attempts": {
            str(key): int(value) for key, value in sorted(guide_attempts.items())
        },
        "guide_stuck_turns": guide_stuck,
        "replan_turns": replans,
        "routing_sources": dict(routing_sources),
        "intents": dict(intents),
        "rag_hits": rag_hits,
        "rag_injected": rag_injected,
        "rag_deduped": rag_deduped,
        "rag_used": rag_used,
        "rag_lexical_used": rag_lexical_used,
        "rag_semantic_used": rag_semantic_used,
        "rag_semantic_status": dict(rag_semantic_status),
        "rag_used_rate": round(rag_used / rag_hits, 3) if rag_hits else 0.0,
        "rag_sources": dict(rag_sources),
        "rag_used_sources": dict(rag_used_sources),
        "plan_retries": plan_retries,
        "intent_pre_used": intent_pre_used,
        "intent_pre_turns": intent_pre_turns,
        "intent_pre_tokens": intent_pre_tokens,
        "intent_pre_latency_ms_avg": round(
            intent_pre_latency / max(1, intent_pre_turns), 1
        ),
        "intent_cache_used": intent_cache_used,
        "intent_cache_turns": intent_cache_turns,
        "intent_cache_used_rate": (
            round(intent_cache_used / max(1, intent_cache_turns), 3)
            if intent_cache_turns
            else 0.0
        ),
        "tool_failures": tool_failures,
        "checks_missing_state": checks_missing,
        "unlinked_effects": _unlinked_effects(events),
        "anchor_hit_rate": anchor_hit_rate,
        "core_clue_acquisition_rate": (
            round(core_found / len(core_clues), 3) if core_clues else 1.0
        ),
        "core_clues_found": core_found,
        "core_clues_total": len(core_clues),
        "conclusion_formation_rate": (
            round(len(formed) / len(conclusions), 3) if conclusions else 1.0
        ),
        "conclusions_formed": len(formed),
        "conclusions_total": len(conclusions),
        "evidence_independence_rate": (
            round(sum(independence_scores) / len(independence_scores), 3)
            if independence_scores
            else 1.0
        ),
        "reasoning_hit_rate": (
            round(formed_events / reasoning_attempts, 3)
            if reasoning_attempts
            else (1.0 if formed else 0.0)
        ),
        "ending_id": str(state.get("ending_id") or ""),
        "key_nodes": len(path_nodes),
        "total_key_nodes": len(all_key_nodes),
        "resolved_nodes": anchor_hits,
        "secret_leaks": len(room_report.get("secret_leaks") or []),
        "secret_line_leaks": len(room_report.get("secret_line_leaks") or []),
        "node_leaks": len(room_report.get("node_leaks") or []),
        "ending_leaks": len(room_report.get("ending_leaks") or []),
        "dm_leaks": len(room_report.get("dm_leaks") or []),
        "clue_source_visibility_avg": (
            round(sum(clue_visibility_rates) / len(clue_visibility_rates), 3)
            if clue_visibility_rates
            else None
        ),
        "story_depth_profile_complete_rate": depth.get("character_profile_complete_rate"),
        "story_event_graph_orphans": int(depth.get("event_graph_orphans", 0) or 0),
        "story_desire_conflict_coverage": depth.get("desire_conflict_coverage"),
        "story_scene_plan_coverage": depth.get("scene_plan_coverage"),
        "story_planning_consistency_ok": bool(planning.get("consistency_ok", True)),
        "story_planning_rolling_waves": int(planning.get("rolling_plan_waves", 0) or 0),
        "story_planning_consistency_errors": int(
            planning.get("consistency_error_count", 0) or 0
        ),
        "story_review_ok": bool(review.get("ok", True)),
        "story_review_error_count": int(review.get("error_count", 0) or 0),
        "story_review_warning_count": int(review.get("warning_count", 0) or 0),
        "story_review_revision_count": int(review.get("revision_count", 0) or 0),
        "story_review_llm_used": bool(review.get("llm_review_used", False)),
        "foreshadowing_total": int(foreshadow.get("total_records", 0) or 0),
        "foreshadowing_paid": int(foreshadow.get("paid_count", 0) or 0),
        "foreshadowing_overdue": int(foreshadow.get("overdue_count", 0) or 0),
        "foreshadowing_unresolved_rate": foreshadow.get("unresolved_rate"),
        "narrative_misleading_clues": int(
            narrative_depth.get("misleading_clue_count", 0) or 0
        ),
        "narrative_npc_relation_edges": int(
            narrative_depth.get("npc_relation_edges", 0) or 0
        ),
        "narrative_ending_theme_axis_count": int(
            narrative_depth.get("ending_theme_axis_count", 0) or 0
        ),
        "collaboration": collaboration,
        "agent_flywheels": agent_flywheels,
        "helpful_rate": (collaboration.get("feedback") or {}).get("helpful_rate"),
        "signature": replay_signature(state, events),
    }
    # 故事生成 Agent 与对局主持 Agent 两条飞轮：完整指标保留在 room 上，
    # 同时提供按作用域过滤的视图，避免生成质量与交互体验混算。
    room["flywheel_split"] = split_flywheel_metrics(room)
    room["agent_flywheels"] = summarize_agent_flywheels(collaboration, room)
    return room


def aggregate(rooms: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rooms) or 1
    recalls = [
        room["required_fact_recall_avg"]
        for room in rooms
        if room["required_fact_samples"] > 0
    ]
    signatures = {
        json.dumps(room["signature"], ensure_ascii=False, sort_keys=True)
        for room in rooms
    }
    ending_distribution: Counter[str] = Counter(
        room.get("ending_id") or "none" for room in rooms
    )

    def avg_rate(key: str) -> float:
        values = [float(room.get(key) or 0) for room in rooms]
        return round(sum(values) / len(values), 3) if values else 0.0

    def avg_numeric(key: str) -> float | None:
        values = [
            float(room.get(key))
            for room in rooms
            if isinstance(room.get(key), (int, float))
        ]
        return round(sum(values) / len(values), 3) if values else None

    def sum_numeric(key: str) -> int:
        return sum(int(room.get(key) or 0) for room in rooms)

    collaboration_rows = [
        room.get("collaboration")
        for room in rooms
        if isinstance(room.get("collaboration"), dict)
    ]
    feedback_rows_flat: list[dict[str, Any]] = []
    reason_counts_by_agent: dict[str, dict[str, int]] = {}
    for collab in collaboration_rows:
        feedback = collab.get("feedback") if isinstance(collab.get("feedback"), dict) else {}
        # 聚合时只保留计数，具体明细由 summarize_agent_feedback 从原始 rows 计算。
        # canonical_by_agent 不含 kp_agent 兼容别名镜像，避免跨房间重复计数。
        buckets = (
            feedback.get("canonical_by_agent")
            if isinstance(feedback.get("canonical_by_agent"), dict)
            else feedback.get("by_agent")
        )
        for agent_type, bucket in (buckets or {}).items():
            if not isinstance(bucket, dict):
                continue
            for _ in range(int(bucket.get("up", 0) or 0)):
                feedback_rows_flat.append(
                    {"target_type": "message", "dimension": "helpful", "target_id": f"agent:{agent_type}:agg", "score": 5}
                )
            for _ in range(int(bucket.get("down", 0) or 0)):
                feedback_rows_flat.append(
                    {"target_type": "message", "dimension": "helpful", "target_id": f"agent:{agent_type}:agg", "score": 1}
                )
            # 原因标签在单房间层已按 code 汇总，跨房间直接传加计数，
            # 不重复计入 total/up/down。
            for code, count in (bucket.get("by_reason") or {}).items():
                bucket_counts = reason_counts_by_agent.setdefault(agent_type, {})
                bucket_counts[code] = bucket_counts.get(code, 0) + int(count or 0)

    def avg_numeric_from(rows: list[dict[str, Any]], key: str) -> float | None:
        values = [
            float(row.get(key))
            for row in rows
            if isinstance(row.get(key), (int, float))
        ]
        return round(sum(values) / len(values), 3) if values else None

    agent_feedback_agg = summarize_agent_feedback(feedback_rows_flat)
    for agent_type, counts in reason_counts_by_agent.items():
        canonical = normalize_feedback_agent_type(agent_type)
        for group_key in ("by_agent", "canonical_by_agent"):
            group = agent_feedback_agg.setdefault(group_key, {})
            bucket = group.setdefault(
                canonical,
                {
                    "agent_type": canonical,
                    "total": 0,
                    "up": 0,
                    "down": 0,
                    "helpful_rate": None,
                    "by_reason": {},
                },
            )
            bucket["by_reason"] = dict(counts)
        if canonical == "host_agent":
            alias = agent_feedback_agg.setdefault("by_agent", {}).setdefault(
                "kp_agent",
                {
                    "agent_type": "kp_agent",
                    "alias_of": "host_agent",
                    "total": 0,
                    "up": 0,
                    "down": 0,
                    "helpful_rate": None,
                    "by_reason": {},
                },
            )
            alias["by_reason"] = dict(counts)
        overall = agent_feedback_agg.setdefault("by_reason", {})
        for code, count in counts.items():
            overall[code] = overall.get(code, 0) + int(count)
    def _collab_sum(field: str, *keys: str) -> int:
        total_value = 0
        for item in collaboration_rows:
            node: Any = item.get(field)
            for key in keys:
                node = node.get(key) if isinstance(node, dict) else None
            try:
                total_value += int(node or 0)
            except (TypeError, ValueError):
                continue
        return total_value

    questions_asked_total = sum(
        int(item.get("questions_asked", 0) or 0) for item in collaboration_rows
    )
    questions_answered_total = sum(
        int(item.get("questions_answered", 0) or 0) for item in collaboration_rows
    )
    followup_accepted_resolved = _collab_sum(
        "ai_proposal_followups", "accepted", "resolved"
    )
    followup_accepted_completed = _collab_sum(
        "ai_proposal_followups", "accepted", "next_turn_completed"
    )
    followup_accepted_productive = _collab_sum(
        "ai_proposal_followups", "accepted", "next_turn_productive"
    )
    followup_rejected_resolved = _collab_sum(
        "ai_proposal_followups", "rejected", "resolved"
    )
    followup_rejected_completed = _collab_sum(
        "ai_proposal_followups", "rejected", "next_turn_completed"
    )
    followup_rejected_productive = _collab_sum(
        "ai_proposal_followups", "rejected", "next_turn_productive"
    )
    wait_events_total = _collab_sum("terminal_wait", "events")
    wait_info_total = _collab_sum("terminal_wait", "with_info_or_cost")
    wait_responded_total = _collab_sum("terminal_wait", "responded")
    recovery_turns_total = _collab_sum("player_collaboration", "recovery_turns")
    recovery_completed_total = _collab_sum(
        "player_collaboration", "recovery_next_turn_completed"
    )
    brief_edits_total = _collab_sum("story_collaboration", "brief_edits")
    draft_approvals_total = _collab_sum("story_collaboration", "draft_approvals")
    draft_rejections_total = _collab_sum("story_collaboration", "draft_rejections")
    draft_materialized_total = _collab_sum(
        "story_collaboration", "draft_materialized"
    )
    brief_applied_total = _collab_sum("story_collaboration", "brief_applied")
    collaboration_summary = {
        "rooms": len(collaboration_rows),
        "questions_asked": questions_asked_total,
        "questions_answered": questions_answered_total,
        "ask_answer_rate": (
            round(questions_answered_total / questions_asked_total, 3)
            if questions_asked_total
            else None
        ),
        "terminal_wait_turns": sum(int(item.get("terminal_wait_turns", 0) or 0) for item in collaboration_rows),
        "terminal_wait": {
            "events": wait_events_total,
            "with_info_or_cost": wait_info_total,
            "info_or_cost_rate": (
                round(wait_info_total / wait_events_total, 3)
                if wait_events_total
                else None
            ),
            "responded": wait_responded_total,
            "response_rate": (
                round(wait_responded_total / wait_events_total, 3)
                if wait_events_total
                else None
            ),
        },
        "story_collaboration": {
            "brief_edits": brief_edits_total,
            "draft_approvals": draft_approvals_total,
            "draft_rejections": draft_rejections_total,
            "draft_materialized": draft_materialized_total,
            "brief_applied": brief_applied_total,
            "brief_adoption_rate": (
                round(brief_applied_total / brief_edits_total, 3)
                if brief_edits_total
                else None
            ),
            "draft_adoption_rate": (
                round(draft_materialized_total / draft_approvals_total, 3)
                if draft_approvals_total
                else None
            ),
        },
        "ai_proposal_followups": {
            "accepted": {
                "resolved": followup_accepted_resolved,
                "next_turn_completed": followup_accepted_completed,
                "next_turn_productive": followup_accepted_productive,
            },
            "rejected": {
                "resolved": followup_rejected_resolved,
                "next_turn_completed": followup_rejected_completed,
                "next_turn_productive": followup_rejected_productive,
            },
            "accepted_next_turn_completion_rate": (
                round(followup_accepted_completed / followup_accepted_resolved, 3)
                if followup_accepted_resolved
                else None
            ),
            "accepted_next_turn_productive_rate": (
                round(followup_accepted_productive / followup_accepted_resolved, 3)
                if followup_accepted_resolved
                else None
            ),
            "rejected_next_turn_completion_rate": (
                round(followup_rejected_completed / followup_rejected_resolved, 3)
                if followup_rejected_resolved
                else None
            ),
            "rejected_next_turn_productive_rate": (
                round(followup_rejected_productive / followup_rejected_resolved, 3)
                if followup_rejected_resolved
                else None
            ),
        },
        "player_collaboration": {
            "edit_total": _collab_sum("player_collaboration", "edit_total"),
            "edit_turns": _collab_sum("player_collaboration", "edit_turns"),
            "narration_swipes": _collab_sum(
                "player_collaboration", "narration_swipes"
            ),
            "gm_approval_approved": _collab_sum(
                "player_collaboration", "gm_approval_approved"
            ),
            "gm_approval_rejected": _collab_sum(
                "player_collaboration", "gm_approval_rejected"
            ),
            "player_refusals": _collab_sum("player_collaboration", "player_refusals"),
            "corrections": _collab_sum("player_collaboration", "corrections"),
            "failed_turns": _collab_sum("player_collaboration", "failed_turns"),
            "fallback_turns": _collab_sum("player_collaboration", "fallback_turns"),
            "validation_blocked_turns": _collab_sum(
                "player_collaboration", "validation_blocked_turns"
            ),
            "recovery_turns": recovery_turns_total,
            "recovery_next_turn_completed": recovery_completed_total,
            "recovery_completion_rate": (
                round(recovery_completed_total / recovery_turns_total, 3)
                if recovery_turns_total
                else None
            ),
        },
        "turn_taking": {
            "human_action_turns": _collab_sum("turn_taking", "human_action_turns"),
            "rotations": _collab_sum("turn_taking", "rotations"),
            "out_of_turn_violations": _collab_sum(
                "turn_taking", "out_of_turn_violations"
            ),
            "ai_direct_actions": _collab_sum("turn_taking", "ai_direct_actions"),
            "ai_authorized_actions": _collab_sum(
                "turn_taking", "ai_authorized_actions"
            ),
            "ai_proxy_action_violations": _collab_sum(
                "turn_taking", "ai_proxy_action_violations"
            ),
            "ai_duplicate_proposal_violations": _collab_sum(
                "turn_taking", "ai_duplicate_proposal_violations"
            ),
            "ai_unsolicited_proposal_violations": _collab_sum(
                "turn_taking", "ai_unsolicited_proposal_violations"
            ),
            "ai_violations_total": _collab_sum("turn_taking", "ai_violations_total"),
        },
        "ai_proposal_accepted": sum(
            int((item.get("ai_proposals") or {}).get("accepted", 0) or 0)
            for item in collaboration_rows
        ),
        "ai_proposal_rejected": sum(
            int((item.get("ai_proposals") or {}).get("rejected", 0) or 0)
            for item in collaboration_rows
        ),
        "ai_proposal_pending": sum(
            int((item.get("ai_proposals") or {}).get("pending", 0) or 0)
            for item in collaboration_rows
        ),
        "gm_assist_queries": sum(int(item.get("gm_assist_queries", 0) or 0) for item in collaboration_rows),
        "gm_assist_adopted": sum(int(item.get("gm_assist_adopted", 0) or 0) for item in collaboration_rows),
        "kp_ooc": {
            "queries": _collab_sum("kp_ooc", "queries"),
            "replies": _collab_sum("kp_ooc", "replies"),
            "fallback_replies": _collab_sum("kp_ooc", "fallback_replies"),
            "guarded_replies": _collab_sum("kp_ooc", "guarded_replies"),
            "state_changes": _collab_sum("kp_ooc", "state_changes"),
            "llm_success_rate": (
                round(
                    sum(
                        float((item.get("kp_ooc") or {}).get("llm_success_rate") or 0)
                        * int((item.get("kp_ooc") or {}).get("replies") or 0)
                        for item in collaboration_rows
                    )
                    / max(1, _collab_sum("kp_ooc", "replies")),
                    3,
                )
                if _collab_sum("kp_ooc", "replies")
                else None
            ),
            "response_rate": (
                round(
                    _collab_sum("kp_ooc", "replies")
                    / max(1, _collab_sum("kp_ooc", "queries")),
                    3,
                )
                if _collab_sum("kp_ooc", "queries")
                else None
            ),
            "avg_latency_ms": avg_numeric_from(
                [
                    (item.get("kp_ooc") or {})
                    for item in collaboration_rows
                    if isinstance(item.get("kp_ooc"), dict)
                ],
                "avg_latency_ms",
            ),
            "total_tokens": _collab_sum("kp_ooc", "total_tokens"),
        },
        "agent_feedback": agent_feedback_agg,
        "collaboration_score_avg": avg_numeric_from(collaboration_rows, "collaboration_score"),
    }
    agent_flywheels_summary: dict[str, Any] = {}
    for agent_type in (
        "story_agent",
        "host_agent",
        "kp_agent",
        "ai_player_agent",
        "character_agent",
    ):
        scores = [
            float((room.get("agent_flywheels") or {}).get(agent_type, {}).get("score"))
            for room in rooms
            if isinstance(room.get("agent_flywheels"), dict)
            and isinstance(
                ((room.get("agent_flywheels") or {}).get(agent_type) or {}).get("score"),
                (int, float),
            )
        ]
        agent_flywheels_summary[agent_type] = {
            "score_avg": round(sum(scores) / len(scores), 3) if scores else None,
            "feedback": agent_feedback_agg.get("by_agent", {}).get(agent_type, {}),
        }

    ft_samples_total = sum(
        int(room.get("first_token_samples") or 0) for room in rooms
    )

    def _ft_weighted(key: str) -> float | None:
        weighted = [
            (float(room.get(key)), int(room.get("first_token_samples") or 0))
            for room in rooms
            if isinstance(room.get(key), (int, float))
            and int(room.get("first_token_samples") or 0) > 0
        ]
        if not weighted:
            return None
        total_weight = sum(weight for _value, weight in weighted)
        return (
            round(
                sum(value * weight for value, weight in weighted) / total_weight,
                1,
            )
            if total_weight
            else None
        )

    ft_streamed_total = sum(
        int(room.get("first_token_streamed_turns") or 0) for room in rooms
    )
    ft_within_values = [
        room.get("first_token_within_target_rate")
        for room in rooms
        if isinstance(room.get("first_token_within_target_rate"), (int, float))
        and int(room.get("first_token_samples") or 0) > 0
    ]
    ft_max_values = [
        float(room.get("first_token_ms_max"))
        for room in rooms
        if isinstance(room.get("first_token_ms_max"), (int, float))
    ]
    first_token_summary = {
        "first_token_samples": ft_samples_total,
        "first_token_ms_avg": _ft_weighted("first_token_ms_avg"),
        "first_token_ms_p50": _ft_weighted("first_token_ms_p50"),
        "first_token_ms_p95": _ft_weighted("first_token_ms_p95"),
        "first_token_ms_max": round(max(ft_max_values), 1) if ft_max_values else None,
        "narrate_first_token_ms_avg": _ft_weighted(
            "narrate_first_token_ms_avg"
        ),
        "narrate_first_token_ms_p95": _ft_weighted(
            "narrate_first_token_ms_p95"
        ),
        "first_token_streamed_turns": ft_streamed_total,
        "first_token_buffered_turns": max(0, ft_samples_total - ft_streamed_total),
        "first_token_streamed_rate": (
            round(ft_streamed_total / ft_samples_total, 3)
            if ft_samples_total
            else None
        ),
        "first_token_target_ms": int(
            getattr(settings, "first_token_target_ms", 6000)
        ),
        "first_token_within_target_rate": (
            round(sum(ft_within_values) / len(ft_within_values), 3)
            if ft_within_values
            else None
        ),
    }
    summary = {
        "rooms": len(rooms),
        "completion_rate": round(
            sum(1 for room in rooms if room["completed"]) / total, 3
        ),
        "ending_rate": round(
            sum(1 for room in rooms if room["ending_reached"]) / total, 3
        ),
        "errors": sum(room["errors"] for room in rooms),
        "extra_turns": sum(int(room.get("extra_turns") or 0) for room in rooms),
        "llm_errors": sum(room["llm_errors"] for room in rooms),
        "llm_fallbacks": sum(room["llm_fallbacks"] for room in rooms),
        "llm_calls": sum(int(room.get("llm_calls") or 0) for room in rooms),
        "prompt_tokens": sum(int(room.get("prompt_tokens") or 0) for room in rooms),
        "completion_tokens": sum(
            int(room.get("completion_tokens") or 0) for room in rooms
        ),
        "total_tokens": sum(int(room.get("total_tokens") or 0) for room in rooms),
        "llm_latency_ms_total": round(
            sum(float(room.get("llm_latency_ms") or 0) for room in rooms), 1
        ),
        "llm_latency_ms_avg": round(
            sum(float(room.get("llm_latency_ms") or 0) for room in rooms)
            / max(1, sum(int(room.get("llm_calls") or 0) for room in rooms)),
            1,
        ),
        "rag_hits": sum(int(room.get("rag_hits") or 0) for room in rooms),
        "rag_injected": sum(int(room.get("rag_injected") or 0) for room in rooms),
        "rag_deduped": sum(int(room.get("rag_deduped") or 0) for room in rooms),
        "rag_used": sum(int(room.get("rag_used") or 0) for room in rooms),
        "rag_lexical_used": sum(
            int(room.get("rag_lexical_used") or 0) for room in rooms
        ),
        "rag_semantic_used": sum(
            int(room.get("rag_semantic_used") or 0) for room in rooms
        ),
        "rag_semantic_status": _merge_counters(
            room.get("rag_semantic_status") for room in rooms
        ),
        "rag_used_rate": (
            round(
                sum(int(room.get("rag_used") or 0) for room in rooms)
                / max(1, sum(int(room.get("rag_hits") or 0) for room in rooms)),
                3,
            )
            if sum(int(room.get("rag_hits") or 0) for room in rooms)
            else 0.0
        ),
        "rag_sources": _merge_counters(room.get("rag_sources") for room in rooms),
        "rag_used_sources": _merge_counters(
            room.get("rag_used_sources") for room in rooms
        ),
        "duration_ms_avg": round(
            sum(float(room.get("duration_ms") or 0) for room in rooms) / total, 1
        ),
        "avg_action_latency_ms": round(
            sum(float(room.get("avg_action_latency_ms") or 0) for room in rooms)
            / total,
            1,
        ),
        **first_token_summary,
        "core_clue_acquisition_rate": avg_rate("core_clue_acquisition_rate"),
        "conclusion_formation_rate": avg_rate("conclusion_formation_rate"),
        "evidence_independence_rate": avg_rate("evidence_independence_rate"),
        "reasoning_hit_rate": avg_rate("reasoning_hit_rate"),
        "deadlock_rate": round(
            1 - sum(1 for room in rooms if room["ending_reached"]) / total,
            3,
        ),
        "ending_distribution": dict(ending_distribution),
        "required_fact_recall_avg": (
            round(sum(recalls) / len(recalls), 3) if recalls else 1.0
        ),
        "required_fact_samples": sum(room["required_fact_samples"] for room in rooms),
        "missing_required_facts": sum(room["missing_required_facts"] for room in rooms),
        "required_fact_sources": _merge_counters(
            room.get("required_fact_sources") for room in rooms
        ),
        "contradictions": sum(room["contradictions"] for room in rooms),
        "validation_blocked": sum(room["validation_blocked"] for room in rooms),
        "flagged_turns": sum(room["flagged_turns"] for room in rooms),
        "guide_stuck_turns": sum(room["guide_stuck_turns"] for room in rooms),
        "replan_turns": sum(room["replan_turns"] for room in rooms),
        "tool_failures": sum(room["tool_failures"] for room in rooms),
        "plan_retries": sum(int(room.get("plan_retries") or 0) for room in rooms),
        "intent_pre_used": sum(int(room.get("intent_pre_used") or 0) for room in rooms),
        "intent_pre_turns": sum(
            int(room.get("intent_pre_turns") or 0) for room in rooms
        ),
        "intent_pre_tokens": sum(
            int(room.get("intent_pre_tokens") or 0) for room in rooms
        ),
        "intent_pre_used_rate": (
            round(
                sum(int(room.get("intent_pre_used") or 0) for room in rooms)
                / max(1, sum(int(room.get("intent_pre_turns") or 0) for room in rooms)),
                3,
            )
            if sum(int(room.get("intent_pre_turns") or 0) for room in rooms)
            else 0.0
        ),
        "intent_pre_latency_ms_avg": round(
            sum(
                float(room.get("intent_pre_latency_ms_avg") or 0)
                * int(room.get("intent_pre_turns") or 0)
                for room in rooms
            )
            / max(1, sum(int(room.get("intent_pre_turns") or 0) for room in rooms)),
            1,
        ),
        "intent_cache_used": sum(
            int(room.get("intent_cache_used") or 0) for room in rooms
        ),
        "intent_cache_turns": sum(
            int(room.get("intent_cache_turns") or 0) for room in rooms
        ),
        "intent_cache_used_rate": (
            round(
                sum(int(room.get("intent_cache_used") or 0) for room in rooms)
                / max(
                    1,
                    sum(int(room.get("intent_cache_turns") or 0) for room in rooms),
                ),
                3,
            )
            if sum(int(room.get("intent_cache_turns") or 0) for room in rooms)
            else 0.0
        ),
        "checks_missing_state": sum(room["checks_missing_state"] for room in rooms),
        "unlinked_effects": sum(room["unlinked_effects"] for room in rooms),
        "anchor_hit_rate": round(
            sum(room["anchor_hit_rate"] for room in rooms) / total, 3
        ),
        "secret_leaks": sum(room["secret_leaks"] for room in rooms),
        "secret_line_leaks": sum(room["secret_line_leaks"] for room in rooms),
        "node_leaks": sum(room["node_leaks"] for room in rooms),
        "ending_leaks": sum(room["ending_leaks"] for room in rooms),
        "dm_leaks": sum(room["dm_leaks"] for room in rooms),
        "guide_attempts": _merge_counters(room["guide_attempts"] for room in rooms),
        "routing_sources": _merge_counters(room["routing_sources"] for room in rooms),
        "intents": _merge_counters(room["intents"] for room in rooms),
        "clue_source_visibility_avg": avg_numeric("clue_source_visibility_avg"),
        "story_depth_profile_complete_rate": avg_numeric(
            "story_depth_profile_complete_rate"
        ),
        "story_event_graph_orphans": sum_numeric("story_event_graph_orphans"),
        "story_desire_conflict_coverage": avg_numeric("story_desire_conflict_coverage"),
        "story_scene_plan_coverage": avg_numeric("story_scene_plan_coverage"),
        "story_planning_consistency_ok": all(
            bool(room.get("story_planning_consistency_ok", True)) for room in rooms
        ),
        "story_planning_rolling_waves": sum_numeric("story_planning_rolling_waves"),
        "story_planning_consistency_errors": sum_numeric(
            "story_planning_consistency_errors"
        ),
        "story_review_ok": all(bool(room.get("story_review_ok", True)) for room in rooms),
        "story_review_error_count": sum_numeric("story_review_error_count"),
        "story_review_warning_count": sum_numeric("story_review_warning_count"),
        "story_review_revision_count": sum_numeric("story_review_revision_count"),
        "foreshadowing_total": sum_numeric("foreshadowing_total"),
        "foreshadowing_paid": sum_numeric("foreshadowing_paid"),
        "foreshadowing_overdue": sum_numeric("foreshadowing_overdue"),
        "foreshadowing_unresolved_rate": avg_numeric("foreshadowing_unresolved_rate"),
        "narrative_misleading_clues": sum_numeric("narrative_misleading_clues"),
        "narrative_npc_relation_edges": sum_numeric("narrative_npc_relation_edges"),
        "narrative_ending_theme_axis_count": avg_numeric(
            "narrative_ending_theme_axis_count"
        ),
        "collaboration": collaboration_summary,
        "agent_flywheels": agent_flywheels_summary,
        "assist_quality": assist_quality_metrics(),
        "narrative_quality": narrative_quality_metrics(),
        "story_chain_quality": story_chain_quality_metrics(),
        "narrative_playtests": _narrative_playtest_metrics(),
        "helpful_rate": agent_feedback_agg.get("helpful_rate"),
        "replay_consistent": len(signatures) <= 1,
        "replay_samples": len(rooms),
    }
    summary["flywheel_split"] = split_flywheel_metrics(summary)
    if isinstance(summary.get("agent_flywheels"), dict):
        summary["agent_flywheels"].setdefault("kp_agent", {})[
            "assist_quality"
        ] = summary.get("assist_quality") or {}
    return summary


def _merge_counters(counters) -> dict[str, int]:
    merged: Counter[str] = Counter()
    for counter in counters:
        for key, value in (counter or {}).items():
            merged[str(key)] += int(value)
    return dict(sorted(merged.items()))


def compare_to_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
    *,
    max_completion_drop: float = 0.05,
    max_recall_drop: float = 0.05,
    max_anchor_drop: float = 0.05,
    max_contradiction_increase: int = 1,
    max_tool_failure_increase: int = 0,
    max_clue_visibility_drop: float = 0.05,
    max_story_depth_drop: float = 0.05,
    max_foreshadowing_overdue_increase: int = 1,
    tier: str | None = None,
    require_replay: bool = True,
) -> dict[str, Any]:
    reasons: list[str] = []
    if tier:
        cfg = get_tier_config(tier)
        th = cfg.get("thresholds") or {}
        max_completion_drop = float(th.get("max_completion_drop", max_completion_drop))
        max_recall_drop = float(th.get("max_recall_drop", max_recall_drop))
        max_anchor_drop = float(th.get("max_anchor_drop", max_anchor_drop))
        max_contradiction_increase = int(
            th.get("max_contradiction_increase", max_contradiction_increase)
        )
        max_tool_failure_increase = int(
            th.get("max_tool_failure_increase", max_tool_failure_increase)
        )
        max_clue_visibility_drop = float(
            th.get("max_clue_visibility_drop", max_clue_visibility_drop)
        )
        max_story_depth_drop = float(
            th.get("max_story_depth_drop", max_story_depth_drop)
        )
        max_foreshadowing_overdue_increase = int(
            th.get("max_foreshadowing_overdue_increase", max_foreshadowing_overdue_increase)
        )
    def _room_count(data: dict[str, Any], fallback: int = 1) -> int:
        raw = data.get("rooms")
        if raw is None:
            return max(1, int(fallback or 1))
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return max(1, int(fallback or 1))

    current_rooms = _room_count(current)
    baseline_rooms = _room_count(baseline, current_rooms)

    def _per_room(data: dict[str, Any], rooms: int, key: str) -> float:
        return float(data.get(key) or 0) / rooms

    for key in (
        "secret_leaks",
        "secret_line_leaks",
        "node_leaks",
        "ending_leaks",
        "dm_leaks",
    ):
        if int(current.get(key) or 0) > 0:
            reasons.append(f"{key}={current[key]}，必须为 0")
    if int(current.get("errors") or 0) > 0:
        reasons.append(f"errors={current['errors']}，必须为 0")
    if int(current.get("checks_missing_state") or 0) > 0:
        reasons.append("check 缺少 state")
    if int(current.get("unlinked_effects") or 0) > 0:
        reasons.append("存在没有 state.changed 的效果应用")
    if require_replay and not current.get("replay_consistent", True):
        # 真实模型非确定性：多局基线不把它当回归，仍可在报表里查看。
        reasons.append("重复局回放签名不一致")
    if (
        float(current.get("completion_rate") or 0)
        < float(baseline.get("completion_rate") or 0) - max_completion_drop
    ):
        reasons.append("完成率下降超过阈值")
    if (
        float(current.get("required_fact_recall_avg") or 0)
        < float(baseline.get("required_fact_recall_avg") or 0) - max_recall_drop
    ):
        reasons.append("必需事实召回率下降超过阈值")
    if (
        float(current.get("anchor_hit_rate") or 0)
        < float(baseline.get("anchor_hit_rate") or 0) - max_anchor_drop
    ):
        reasons.append("锚点命中率下降超过阈值")
    # 计数量是跨房间求和；样本房间数不同时按每房间平均值比较，避免样本变多
    # 导致同类问题总数同步放大而被误判为回归。
    if (
        _per_room(current, current_rooms, "contradictions")
        > _per_room(baseline, baseline_rooms, "contradictions")
        + max_contradiction_increase
    ):
        reasons.append("矛盾检出数增加超过阈值")
    if (
        _per_room(current, current_rooms, "tool_failures")
        > _per_room(baseline, baseline_rooms, "tool_failures")
        + max_tool_failure_increase
    ):
        reasons.append("工具失败数增加超过阈值")
    # v4 故事深度/规划/审查/伏笔与协同回归规则（字段不存在时不误报）。
    if current.get("story_planning_consistency_ok") is False:
        reasons.append("故事规划一致性检查未通过")
    if int(current.get("story_event_graph_orphans") or 0) > 0:
        reasons.append("事件图存在 orphan")
    if int(current.get("story_review_error_count") or 0) > 0:
        reasons.append("生成后审查存在 error")
    if current.get("story_review_ok") is False:
        reasons.append("story_review ok=false")
    if "story_review_warning_count" in current and "story_review_warning_count" in baseline:
        if _per_room(
            current, current_rooms, "story_review_warning_count"
        ) > _per_room(baseline, baseline_rooms, "story_review_warning_count") + 2:
            reasons.append("故事审查 warning 增加超过阈值")
    if "clue_source_visibility_avg" in current and "clue_source_visibility_avg" in baseline:
        if isinstance(current.get("clue_source_visibility_avg"), (int, float)) and isinstance(
            baseline.get("clue_source_visibility_avg"), (int, float)
        ):
            if float(current["clue_source_visibility_avg"]) < float(
                baseline["clue_source_visibility_avg"]
            ) - max_clue_visibility_drop:
                reasons.append("线索来源可见性下降超过阈值")
    if "story_depth_profile_complete_rate" in current and "story_depth_profile_complete_rate" in baseline:
        if isinstance(current.get("story_depth_profile_complete_rate"), (int, float)) and isinstance(
            baseline.get("story_depth_profile_complete_rate"), (int, float)
        ):
            if float(current["story_depth_profile_complete_rate"]) < float(
                baseline["story_depth_profile_complete_rate"]
            ) - max_story_depth_drop:
                reasons.append("角色档案深度完整率下降超过阈值")
    if "foreshadowing_overdue" in current and "foreshadowing_overdue" in baseline:
        if _per_room(
            current, current_rooms, "foreshadowing_overdue"
        ) > _per_room(baseline, baseline_rooms, "foreshadowing_overdue") + max_foreshadowing_overdue_increase:
            reasons.append("伏笔超期数增加超过阈值")
    additive_delta_keys = {
        "contradictions",
        "tool_failures",
        "guide_stuck_turns",
        "foreshadowing_overdue",
        "story_review_warning_count",
    }
    deltas: dict[str, float] = {}
    for key in (
        "completion_rate",
        "required_fact_recall_avg",
        "anchor_hit_rate",
        "contradictions",
        "tool_failures",
        "guide_stuck_turns",
        "clue_source_visibility_avg",
        "story_depth_profile_complete_rate",
        "foreshadowing_overdue",
        "story_review_warning_count",
    ):
        if key in additive_delta_keys:
            delta = _per_room(current, current_rooms, key) - _per_room(
                baseline, baseline_rooms, key
            )
        else:
            delta = float(current.get(key) or 0) - float(baseline.get(key) or 0)
        deltas[key] = round(delta, 3)
    return {
        "regression": bool(reasons),
        "reasons": reasons,
        "deltas": deltas,
    }


def report_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    split = (
        summary.get("flywheel_split")
        if isinstance(summary.get("flywheel_split"), dict)
        else {}
    )
    if not split:
        split = split_flywheel_metrics(summary)
    story_split = split.get("story_agent") or {}
    host_split = split.get("host_agent") or {}
    collab_summary_for_feedback = (
        summary.get("collaboration")
        if isinstance(summary.get("collaboration"), dict)
        else {}
    )
    agent_feedback_by_agent = (
        (collab_summary_for_feedback.get("agent_feedback") or {}).get("by_agent")
        if isinstance(
            collab_summary_for_feedback.get("agent_feedback"), dict
        )
        else {}
    ) or {}

    def _feedback_rate(agent_key: str) -> Any:
        bucket = agent_feedback_by_agent.get(agent_key)
        return bucket.get("helpful_rate") if isinstance(bucket, dict) else None

    lines = [
        "# 飞轮基线报告",
        "",
        f"- 场景：{', '.join(report.get('scenarios') or []) or '全部'}",
        f"- Provider：`{report.get('provider')}` / `{report.get('model')}`"
        + (f" / effort=`{report['effort']}`" if report.get("effort") else ""),
        f"- 房间数：{summary['rooms']}，重复局：{summary['replay_samples']}",
        "",
        "## 拆分飞轮（默认展示：故事生成 Agent / 对局主持 Agent）",
        "",
        "| 飞轮 | 分数 | 硬门槛 | 关键指标 |",
        "| --- | --- | --- | --- |",
        f"| 故事生成 Agent | {story_split.get('score')} | "
        f"{(story_split.get('hard_pass') or {}).get('passed')} | "
        f"深度 {summary.get('story_depth_profile_complete_rate')} / "
        f"审查 error {summary.get('story_review_error_count', 0)} / "
        f"伏笔超期 {summary.get('foreshadowing_overdue', 0)} / "
        f"反馈有帮助率 {_feedback_rate('story_agent')} |",
        f"| 对局主持 Agent | {host_split.get('score')} | "
        f"{(host_split.get('hard_pass') or {}).get('passed')} | "
        f"完成率 {summary.get('completion_rate')} / "
        f"事实召回 {summary.get('required_fact_recall_avg')} / "
        f"泄露 {summary.get('leaks') if summary.get('leaks') is not None else report.get('leaks', 0)} / "
        f"反馈有帮助率 {_feedback_rate('host_agent')}（旧 kp_agent 别名 {_feedback_rate('kp_agent')}） |",
        "",
        "> 旧四档综合指标保留为历史兼容视图；拆分飞轮为默认评估口径。",
        "",
        "### AI 辅助 KP 质量指标（提升质量专用；硬约束与主观 rubric 分开）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 硬约束回归 | {(summary.get('assist_quality') or {}).get('hard_cases_passed')}/"
        f"{(summary.get('assist_quality') or {}).get('hard_cases_total')}"
        f"（{(summary.get('assist_quality') or {}).get('hard_pass_rate')}） |",
        f"| 真实模型边界检查 | {(summary.get('assist_quality') or {}).get('live_cases_passed')}/"
        f"{(summary.get('assist_quality') or {}).get('live_cases_total')}"
        f"（model={(summary.get('assist_quality') or {}).get('live_model')}） |",
        f"| 对抗边界集 | {(summary.get('assist_quality') or {}).get('adversarial_cases_total')} 条 / "
        f"{len((summary.get('assist_quality') or {}).get('adversarial_categories') or [])} 类 |",
        f"| 主观 rubric | {(summary.get('assist_quality') or {}).get('rubric_version')} |",
        f"| 质量门禁 | {(summary.get('assist_quality') or {}).get('quality_gate_passed')} |",
        "",
        "### 叙事质量中台评测（完整故事 .md）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 样本数 / 通过 | {(summary.get('narrative_quality') or {}).get('samples', 0)} / "
        f"{(summary.get('narrative_quality') or {}).get('passed', 0)} |",
        f"| 平均分 / 通过率 | {(summary.get('narrative_quality') or {}).get('average_score')} / "
        f"{(summary.get('narrative_quality') or {}).get('pass_rate')} |",
        f"| Rubric / 模型 | {(summary.get('narrative_quality') or {}).get('rubric_versions')} / "
        f"{(summary.get('narrative_quality') or {}).get('models')} |",
        f"| 硬门槛失败分布 | {(summary.get('narrative_quality') or {}).get('hard_gate_failure_counts')} |",
        f"| 自动改写复评关联 | {(summary.get('narrative_quality') or {}).get('revision_linked_samples', 0)} |",
        "",
        "### 故事链路与分支评测（测试中台）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 评测样本 / 通过 | {(summary.get('story_chain_quality') or {}).get('evaluations', 0)} / "
        f"{(summary.get('story_chain_quality') or {}).get('passed', 0)} |",
        f"| 通过率 / 平均分 | {(summary.get('story_chain_quality') or {}).get('pass_rate')} / "
        f"{(summary.get('story_chain_quality') or {}).get('average_score')} |",
        f"| 按模式分布 | {(summary.get('story_chain_quality') or {}).get('by_mode')} |",
        f"| 按玩法分布 | {(summary.get('story_chain_quality') or {}).get('by_play_mode')} |",
        f"| 硬门槛失败分布 | {(summary.get('story_chain_quality') or {}).get('hard_gate_failure_counts')} |",
        f"| 分支 Agent 用量（tokens / cost） | "
        f"{((summary.get('story_chain_quality') or {}).get('usage') or {}).get('branch_agent', {}).get('total_tokens', 0)} / "
        f"{((summary.get('story_chain_quality') or {}).get('usage') or {}).get('branch_agent', {}).get('cost_usd', 0.0)} |",
        f"| 分支评测用量（records / tokens / cost） | "
        f"{((summary.get('story_chain_quality') or {}).get('usage') or {}).get('branch_eval', {}).get('records', 0)} / "
        f"{((summary.get('story_chain_quality') or {}).get('usage') or {}).get('branch_eval', {}).get('total_tokens', 0)} / "
        f"{((summary.get('story_chain_quality') or {}).get('usage') or {}).get('branch_eval', {}).get('cost_usd', 0.0)} |",
        "",
        "### 对局试玩采集（真实房间逐回合）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 试玩样本 / 平均回合 | {(summary.get('narrative_playtests') or {}).get('samples', 0)} / "
        f"{(summary.get('narrative_playtests') or {}).get('average_turns')} |",
        f"| 红线报告数 / 比例 | {(summary.get('narrative_playtests') or {}).get('red_line_reports', 0)} / "
        f"{(summary.get('narrative_playtests') or {}).get('red_line_rate')} |",
        f"| 真相/秘密泄露 | {(summary.get('narrative_playtests') or {}).get('truth_or_secret_leaks', 0)} |",
        f"| 失败检定无后果 | {(summary.get('narrative_playtests') or {}).get('failed_checks_without_consequence', 0)} |",
        "",
        "### KP(AI) 只读桌聊（OOC）指标",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 查询 / 回复 | {((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('queries')} / "
        f"{((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('replies')} |",
        f"| 模型成功率 | {((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('llm_success_rate')} |",
        f"| 安全守卫替换 | {((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('guarded_replies')} |",
        f"| 状态修改（必须 0） | {((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('state_changes')} |",
        f"| 平均延迟 ms / tokens | {((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('avg_latency_ms')} / "
        f"{((summary.get('collaboration') or {}).get('kp_ooc') or {}).get('total_tokens')} |",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 完成率 | {summary['completion_rate']:.0%} |",
        f"| 结局率 | {summary['ending_rate']:.0%} |",
        f"| 锚点命中率 | {summary['anchor_hit_rate']:.0%} |",
        f"| 必需事实召回率 | {summary['required_fact_recall_avg']:.3f} |",
        f"| 核心线索获取率 | {float(summary.get('core_clue_acquisition_rate') or 0):.0%} |",
        f"| 结论形成率 | {float(summary.get('conclusion_formation_rate') or 0):.0%} |",
        f"| 证据独立性 | {float(summary.get('evidence_independence_rate') or 0):.3f} |",
        f"| 推理命中率 | {float(summary.get('reasoning_hit_rate') or 0):.0%} |",
        f"| 结局分布 | {summary.get('ending_distribution') or {}} |",
        f"| 卡死率 | {float(summary.get('deadlock_rate') or 0):.0%} |",
        f"| 矛盾检出 | {summary['contradictions']} |",
        f"| 叙事拦截 | {summary['validation_blocked']} |",
        f"| 引导耗尽回合 | {summary['guide_stuck_turns']} |",
        f"| 重规划回合 | {summary['replan_turns']} |",
        f"| 工具失败 | {summary['tool_failures']} |",
        f"| 规划重试回合 | {summary.get('plan_retries', 0)} |",
        f"| 意图预分类 | {summary.get('intent_pre_used', 0)} / "
        f"{summary.get('intent_pre_turns', 0)}"
        f"（{float(summary.get('intent_pre_used_rate') or 0):.0%}）"
        f" · {summary.get('intent_pre_latency_ms_avg', 0)} ms"
        f" · {summary.get('intent_pre_tokens', 0)} tokens |",
        f"| 意图缓存 | {summary.get('intent_cache_used', 0)} / "
        f"{summary.get('intent_cache_turns', 0)}"
        f"（{float(summary.get('intent_cache_used_rate') or 0):.0%}） |",
        f"| 自适应收尾回合 | {summary.get('extra_turns', 0)} |",
        f"| 无事件效果 | {summary['unlinked_effects']} |",
        f"| 回放一致 | {summary['replay_consistent']}"
        + (
            "（真实模型仅作参考）"
            if report.get("provider") not in (None, "mock")
            else ""
        )
        + " |",
        f"| 泄露总数 | {report['leaks']} |",
        f"| LLM 调用 | {summary.get('llm_calls', 0)} |",
        f"| Total tokens | {summary.get('total_tokens', 0)} |",
        f"| LLM 延迟 | {summary.get('llm_latency_ms_total', 0)} ms"
        f"（平均 {summary.get('llm_latency_ms_avg', 0)} ms/次） |",
        f"| 行动延迟均值 | {summary.get('avg_action_latency_ms', 0)} ms |",
        f"| 首字输出速度（avg / p50 / p95 / max） | "
        f"{summary.get('first_token_ms_avg')} / {summary.get('first_token_ms_p50')} / "
        f"{summary.get('first_token_ms_p95')} / {summary.get('first_token_ms_max')} ms"
        f"（样本 {summary.get('first_token_samples', 0)}，流式 "
        f"{float(summary.get('first_token_streamed_rate') or 0):.0%}，"
        f"达标率 {summary.get('first_token_within_target_rate')}） |",
        f"| 叙事模型首字（avg / p95） | "
        f"{summary.get('narrate_first_token_ms_avg')} / "
        f"{summary.get('narrate_first_token_ms_p95')} ms |",
        f"| RAG 命中 / 注入 / 使用 | {summary.get('rag_hits', 0)} / "
        f"{summary.get('rag_injected', 0)} / {summary.get('rag_used', 0)}"
        f"（{float(summary.get('rag_used_rate') or 0):.0%}） |",
        f"| RAG 使用拆分（词面 / 语义） | {summary.get('rag_lexical_used', 0)} / "
        f"{summary.get('rag_semantic_used', 0)}"
        f"（语义状态：{summary.get('rag_semantic_status') or {}}） |",
        f"| RAG 来源 | {summary.get('rag_sources') or {}} |",
        f"| 事实来源 | {summary.get('required_fact_sources') or {}} |",
        f"| 故事档位 | {summary.get('story_tier') or '—'} |",
        f"| 角色档案完整率 | {float(summary.get('story_depth_profile_complete_rate') or 0):.0%} |",
        f"| 事件图 orphan | {summary.get('story_event_graph_orphans', 0)} |",
        f"| 规划一致性 | {summary.get('story_planning_consistency_ok', True)} |",
        f"| 生成审查 error / warning | {summary.get('story_review_error_count', 0)} / {summary.get('story_review_warning_count', 0)} |",
        f"| 线索来源可见性 | {float(summary.get('clue_source_visibility_avg') or 0):.0%} |",
        f"| 伏笔 已回收 / 超期 / 未回收率 | {summary.get('foreshadowing_paid', 0)} / {summary.get('foreshadowing_overdue', 0)} / {summary.get('foreshadowing_unresolved_rate')} |",
        f"| 协同分 | {summary.get('collaboration', {}).get('collaboration_score_avg') if isinstance(summary.get('collaboration'), dict) else None} |",
        f"| 有帮助反馈率 | {summary.get('helpful_rate')} |",
    ]
    collab_summary = (
        summary.get("collaboration")
        if isinstance(summary.get("collaboration"), dict)
        else {}
    )
    story_collab = (
        collab_summary.get("story_collaboration")
        if isinstance(collab_summary.get("story_collaboration"), dict)
        else {}
    )
    followups = (
        collab_summary.get("ai_proposal_followups")
        if isinstance(collab_summary.get("ai_proposal_followups"), dict)
        else {}
    )
    accepted_follow = (
        followups.get("accepted") if isinstance(followups.get("accepted"), dict) else {}
    )
    rejected_follow = (
        followups.get("rejected") if isinstance(followups.get("rejected"), dict) else {}
    )
    player_collab = (
        collab_summary.get("player_collaboration")
        if isinstance(collab_summary.get("player_collaboration"), dict)
        else {}
    )
    terminal_wait = (
        collab_summary.get("terminal_wait")
        if isinstance(collab_summary.get("terminal_wait"), dict)
        else {}
    )
    turn_taking = (
        collab_summary.get("turn_taking")
        if isinstance(collab_summary.get("turn_taking"), dict)
        else {}
    )
    agent_feedback = (
        collab_summary.get("agent_feedback")
        if isinstance(collab_summary.get("agent_feedback"), dict)
        else {}
    )
    lines.extend(
        [
            f"| 协同·GM 故事改稿/草稿 | 改稿 {story_collab.get('brief_edits', 0)} / "
            f"批准 {story_collab.get('draft_approvals', 0)} / "
            f"驳回 {story_collab.get('draft_rejections', 0)} / "
            f"采用 {story_collab.get('draft_materialized', 0)} + "
            f"brief {story_collab.get('brief_applied', 0)} |",
            f"| 协同·AI 提议下一回合 | 采纳 {accepted_follow.get('resolved', 0)} "
            f"完成率 {followups.get('accepted_next_turn_completion_rate')} "
            f"推进率 {followups.get('accepted_next_turn_productive_rate')} / "
            f"拒绝 {rejected_follow.get('resolved', 0)} "
            f"完成率 {followups.get('rejected_next_turn_completion_rate')} "
            f"推进率 {followups.get('rejected_next_turn_productive_rate')} |",
            f"| 协同·玩家编辑/纠偏/恢复 | 编辑 {player_collab.get('edit_total', 0)} 次 / "
            f"纠偏 {player_collab.get('corrections', 0)} / "
            f"失败回合 {player_collab.get('failed_turns', 0)} / "
            f"恢复回合 {player_collab.get('recovery_turns', 0)}"
            f"（完成率 {player_collab.get('recovery_completion_rate')}） |",
            f"| 协同·提问/终局等待 | 回答率 {collab_summary.get('ask_answer_rate')} / "
            f"等待信息代价率 {terminal_wait.get('info_or_cost_rate')} / "
            f"等待响应率 {terminal_wait.get('response_rate')} |",
            f"| 协同·轮转与 AI 违规 | 人类行动 {turn_taking.get('human_action_turns', 0)} / "
            f"轮转 {turn_taking.get('rotations', 0)} / "
            f"违规合计 {turn_taking.get('ai_violations_total', 0)} |",
            f"| 协同·反馈原因 | {agent_feedback.get('by_reason') or {}} |",
        ]
    )
    experiment = (
        report.get("experiment") if isinstance(report.get("experiment"), dict) else {}
    )
    promotion = (
        report.get("promotion") if isinstance(report.get("promotion"), dict) else {}
    )
    if experiment or promotion:
        lines.extend(["", "## 实验管理与晋升建议", ""])
        if experiment:
            lines.append(
                f"- 代码版本：`{experiment.get('code_version', '')}`"
                f" / 分支：`{experiment.get('branch', '')}`"
                f" / dirty：`{experiment.get('dirty', '')}`"
            )
            lines.append(
                f"- 模型：`{experiment.get('model', '')}`"
                f" · 档位：`{experiment.get('tier', '')}`"
                f" · 样本：`{experiment.get('samples', '')}`"
                f" · 基线：`{experiment.get('baseline_path', '')}`"
                f" · 时间：`{experiment.get('generated_at', '')}`"
            )
        if promotion:
            lines.append(
                f"- 建议：`{promotion.get('recommendation', promotion.get('decision', ''))}`"
                f"（decision=`{promotion.get('decision', '')}`，"
                f"rollback={promotion.get('rollback_recommended', False)}）"
            )
    character = report.get("character_agent")
    if character:
        stats = character["summary"]
        lines.extend(
            [
                "",
                "## 角色 Agent 稳定性",
                "",
                "| 指标 | 值 |",
                "| --- | --- |",
                f"| 样本数 | {stats.get('total', 0)} |",
                f"| model 占比 | {float(stats.get('model_rate') or 0):.0%} |",
                f"| 2–3 签名技能 | {float(stats.get('signature_2_3_rate') or 0):.0%} |",
                f"| 姓名有效 | {float(stats.get('name_valid_rate') or 0):.0%} |",
                f"| 职业匹配 | {float(stats.get('occupation_match_rate') or 0):.0%} |",
                f"| 平均延迟 | {stats.get('avg_latency_ms', 0)} ms |",
                f"| Total tokens | {stats.get('total_tokens', 0)} |",
                f"| 失败数 | {stats.get('failures', 0)} |",
            ]
        )
        character_comparison = character.get("comparison")
        if character_comparison:
            lines.extend(
                [
                    "",
                    f"- 角色 Agent regression：`{character_comparison['regression']}`",
                    *[f"- {reason}" for reason in character_comparison["reasons"]],
                ]
            )
    comparison = report.get("comparison")
    if comparison:
        lines.extend(
            [
                "",
                "## 基线比较",
                "",
                f"- regression：`{comparison['regression']}`",
                *[f"- {reason}" for reason in comparison["reasons"]],
            ]
        )
    return "\n".join(lines)
