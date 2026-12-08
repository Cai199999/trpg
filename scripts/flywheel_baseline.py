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
        choices=["coc", "dnd", "custom"],
        help="只跑指定场景；默认 coc",
    )
    parser.add_argument("--repeats", type=int, default=2, help="重复局数，默认 2")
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
    from app.config import settings  # noqa: E402
    from app.infrastructure.db.models import Room, TurnSnapshot  # noqa: E402
    from app.infrastructure.db.repository import GameRepository  # noqa: E402
    from app.infrastructure.db.session import db_session, init_db  # noqa: E402

    init_db()
    selected_keys = args.scenario or ["coc"]
    selected = [scenario for scenario in SCENARIOS if scenario.key in selected_keys]
    runner = EvalRunner()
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
            room_metrics.append(
                summarize_room(
                    room_report,
                    snapshots=snapshots,
                    events=events,
                    state=state,
                    run_sheet=run_sheet,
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
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "provider": settings.llm_provider,
        "model": settings.deepseek_model,
        "effort": settings.llm_reasoning_effort,
        "scenarios": [row["key"] for row in scenario_rows],
        "summary": summary,
        "leaks": leaks,
        "details": scenario_rows,
    }

    if args.baseline:
        baseline_path = Path(args.baseline)
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        comparison = compare_to_baseline(summary, baseline.get("summary") or {})
        report["comparison"] = comparison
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
