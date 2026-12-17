"""飞轮基线：跑独立评测库，汇总指标并与基线比较。

用法：
    .venv/bin/python scripts/flywheel_baseline.py --scenario coc --repeats 2 \
        --out data/golden/flywheel/coc_baseline.json

    .venv/bin/python scripts/flywheel_baseline.py --scenario coc --repeats 2 \
        --baseline data/golden/flywheel/coc_baseline.json

    # 真实模型（读取 .env；--model/--effort 可覆盖）
    .venv/bin/python scripts/flywheel_baseline.py --scenario coc --repeats 1 \
        --real --model deepseek-v4-pro --effort low \
        --out data/golden/flywheel/coc_v4_pro_baseline.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TRPG 飞轮基线")
    parser.add_argument(
        "--scenario",
        action="append",
        choices=["coc", "coc_long", "coc_adversarial", "dnd", "custom"],
        help="只跑指定场景；默认 coc",
    )
    parser.add_argument("--repeats", type=int, default=2, help="重复局数，默认 2")
    parser.add_argument(
        "--max-extra-turns",
        type=int,
        default=6,
        help="固定动作耗尽后按当前节点续接的上限；真实模型建议保留 4–6",
    )
    parser.add_argument(
        "--real",
        action="store_true",
        help="使用 .env 的真实模型配置；默认强制 Mock，保证基线可复现",
    )
    parser.add_argument("--provider", default="", help="覆盖 LLM_PROVIDER")
    parser.add_argument("--model", default="", help="覆盖 DEEPSEEK_MODEL")
    parser.add_argument(
        "--effort",
        choices=["low", "high", "max"],
        default="",
        help="覆盖 LLM_REASONING_EFFORT（仅 v4 推理模型）",
    )
    parser.add_argument("--baseline", help="基线 JSON；提供后做回归比较")
    parser.add_argument(
        "--character-agent",
        action="store_true",
        help="同时跑角色 Agent 稳定性采样（建议与 --real 一起用）",
    )
    parser.add_argument(
        "--character-cases",
        default=str(ROOT / "data" / "golden" / "character_agent" / "cases.json"),
        help="角色 Agent 稳定性用例 JSON",
    )
    parser.add_argument(
        "--character-repeats",
        type=int,
        default=1,
        help="角色 Agent 用例重复次数；默认 1，避免与房间重复数相乘放大成本",
    )
    parser.add_argument(
        "--character-baseline",
        default="",
        help="角色 Agent 基线；提供后做回归比较",
    )
    parser.add_argument(
        "--tier",
        choices=["story_30", "story_45", "story_60", "story_long"],
        default="",
        help="四档故事飞轮档位；提供后使用该档阈值做基线比较",
    )
    parser.add_argument(
        "--out",
        default="",
        help="当前报告输出路径；默认只打印",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db_dir = ROOT / "data" / "eval"
    db_dir.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{db_dir / f'flywheel_{timestamp}.db'}"
    if args.real:
        # 真实模型：保留 .env 的 provider/key；命令行可再覆盖模型与努力级别。
        if args.provider:
            os.environ["LLM_PROVIDER"] = args.provider
        if args.model:
            os.environ["DEEPSEEK_MODEL"] = args.model
        if args.effort:
            os.environ["LLM_REASONING_EFFORT"] = args.effort
    else:
        os.environ["LLM_PROVIDER"] = "mock"
    os.environ["DICE_SEED"] = "7"
    os.environ["AGENT_WORKER_ENABLED"] = "false"
    os.environ["ANALYTICS_ENABLED"] = "false"
    os.environ.setdefault("TEST_ROOM_LIMIT", "50")

    from sqlalchemy import select  # noqa: E402

    from app.application.eval_service import EvalRunner, SCENARIOS  # noqa: E402
    from app.application.flywheel_service import (  # noqa: E402
        aggregate,
        compare_to_baseline,
        report_markdown,
        summarize_room,
    )
    from app.domain.story_flywheel import (  # noqa: E402
        failure_attribution,
        promotion_decision,
    )
    from app.config import settings  # noqa: E402
    from app.infrastructure.db.models import Feedback, Room, TurnSnapshot  # noqa: E402
    from app.infrastructure.db.repository import GameRepository  # noqa: E402
    from app.infrastructure.db.session import db_session, init_db  # noqa: E402

    init_db()
    selected_keys = args.scenario or ["coc"]
    selected = [scenario for scenario in SCENARIOS if scenario.key in selected_keys]
    runner = EvalRunner(max_extra_turns=max(0, args.max_extra_turns))
    eval_report = runner.run(selected, repeats=max(1, args.repeats))
    repo = GameRepository()
    all_rooms: list[dict] = []
    scenario_rows: list[dict] = []

    for scenario in eval_report["scenarios"]:
        room_metrics = []
        for room_report in scenario["rooms"]:
            room_id = int(room_report.get("room_id") or 0)
            if not room_id:
                continue
            with db_session() as session:
                room = session.get(Room, room_id)
                if room is None:
                    continue
                from app.application.debug_snapshot import (
                    backfill_pending_rag_semantics,
                )

                backfill_pending_rag_semantics(session, room_id)
                snapshots = [
                    dict(row.payload_json or {})
                    for row in session.scalars(
                        select(TurnSnapshot)
                        .where(TurnSnapshot.room_id == room_id)
                        .order_by(TurnSnapshot.id)
                    ).all()
                ]
                events = repo.list_events(session, room_id)
                state = dict(room.state_json or {})
                run_sheet = dict(room.run_sheet_json or {})
                duration_min = int(getattr(room, "time_target_min", 30) or 30)
                feedback_rows = [
                    {
                        "target_type": row.target_type,
                        "target_id": row.target_id,
                        "dimension": row.dimension,
                        "score": row.score,
                        "comment": row.comment,
                    }
                    for row in session.scalars(
                        select(Feedback).where(Feedback.room_id == room_id)
                    ).all()
                ]
            room_metrics.append(
                summarize_room(
                    room_report,
                    snapshots=snapshots,
                    events=events,
                    state=state,
                    run_sheet=run_sheet,
                    feedback_rows=feedback_rows,
                    duration_min=duration_min,
                )
            )
        scenario_rows.append(
            {
                "key": scenario["key"],
                "title": scenario["title"],
                "summary": aggregate(room_metrics),
                "rooms": room_metrics,
            }
        )
        all_rooms.extend(room_metrics)

    summary = aggregate(all_rooms)
    summary["replay_consistent"] = all(
        row["summary"]["replay_consistent"] for row in scenario_rows
    )
    summary["replay_samples"] = min(
        (row["summary"]["replay_samples"] for row in scenario_rows), default=0
    )
    leaks = sum(
        summary[key]
        for key in (
            "secret_leaks",
            "secret_line_leaks",
            "node_leaks",
            "ending_leaks",
            "dm_leaks",
        )
    )
    character_report = None
    if args.character_agent:
        character_report = _run_character_agent(
            cases_path=args.character_cases,
            repeats=max(1, args.character_repeats),
            baseline_path=args.character_baseline,
        )

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tier": args.tier or (summary.get("story_tier") or ""),
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "effort": settings.llm_reasoning_effort,
        "scenarios": [row["key"] for row in scenario_rows],
        "summary": summary,
        "leaks": leaks,
        "details": scenario_rows,
    }
    if character_report is not None:
        report["character_agent"] = character_report

    if args.baseline:
        baseline_path = Path(args.baseline)
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        comparison = compare_to_baseline(
            summary,
            baseline.get("summary") or {},
            tier=args.tier or None,
            require_replay=not args.real,
        )
        baseline_summary = baseline.get("summary") or {}
        report["comparison"] = comparison
        report["promotion"] = promotion_decision(
            summary, baseline_summary, comparison
        )
        report["failure_attribution"] = failure_attribution(
            summary, baseline_summary
        )
        report["baseline"] = str(baseline_path)

    markdown = report_markdown(report)
    print(markdown)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[flywheel] JSON: {out_path}")
    if report.get("comparison", {}).get("regression"):
        return 1
    if character_report:
        if int(character_report["summary"].get("failures") or 0) > 0:
            return 1
        if character_report.get("comparison", {}).get("regression"):
            return 1
    return 0


def _run_character_agent(
    cases_path: str, repeats: int, baseline_path: str = ""
) -> dict:
    """进程内跑角色 Agent 稳定性采样，与独立脚本共用同一套指标。"""
    from app.application.character_agent_eval import compare_stability, sample_cases
    from app.application.character_agent_service import CharacterAgentService
    from app.application.profile_service import ProfileService

    data = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    cases = list(data.get("cases") or [])
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    agent = CharacterAgentService()
    form = agent.character_service.get_form(profile["id"])

    def ask(case: dict, history: list[dict[str, str]]) -> dict:
        result = agent.chat(profile["id"], history, draft=form["base_sheet"])
        trace = result.get("trace") or {}
        return {
            "reply": result.get("reply") or "",
            "sheet": result.get("sheet") or {},
            "source": trace.get("source") or "unknown",
            "server_skills": trace.get("server_skills") or [],
            "fallback_fields": trace.get("fallback_fields") or [],
            "latency_ms": trace.get("latency_ms") or 0,
            "total_tokens": trace.get("total_tokens") or 0,
            "cost_usd": trace.get("cost_usd") or 0.0,
        }

    sampled = sample_cases(cases, repeats, ask)
    report = {
        "summary": sampled["summary"],
        "failures": sampled["failures"],
        "rows": sampled["rows"],
    }
    if baseline_path:
        baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        report["comparison"] = compare_stability(sampled["summary"], baseline)
        report["baseline"] = baseline_path
    return report


if __name__ == "__main__":
    raise SystemExit(main())
