#!/usr/bin/env python3
"""叙事质量中台·回归长跑 CLI。

用法：
  # 1) 创建/更新跨故事回归集
  python scripts/narrative_regression_longrun.py --suite-file data/regression_suite.json

  # 2) 入队一次无经验基线并执行
  python scripts/narrative_regression_longrun.py --suite-id 1 --experience-mode none --execute

  # 3) 入队一次 active 经验约束复测并配对基线执行
  python scripts/narrative_regression_longrun.py --suite-id 1 --baseline-run-id 1 --experience-mode active --execute

  # 调度检查（写入自定义周期配置后由 worker/CI 调用）：
  python scripts/narrative_regression_longrun.py --tick
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _write_report(path: str | Path | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[regression] report -> {target}", flush=True)


def run(args: argparse.Namespace) -> dict[str, Any]:
    from app.application.narrative_regression_service import NarrativeRegressionService
    from app.infrastructure.db.session import init_db

    init_db()
    service = NarrativeRegressionService()
    report: dict[str, Any] = {}
    if args.suite_file:
        spec = json.loads(Path(args.suite_file).read_text(encoding="utf-8"))
        cases = spec if isinstance(spec, list) else (spec.get("cases") or [])
        spec_meta = spec if isinstance(spec, dict) else {}
        suite = service.create_or_update_suite(
            name=args.suite_name or spec_meta.get("name") or Path(args.suite_file).stem,
            description=args.description or spec_meta.get("description") or "",
            cases=cases,
        )
        report["suite"] = suite
        print(
            f"[regression] suite={suite['suite_id']} name={suite['name']} "
            f"version={suite['version']} cases={suite['case_count']} created={suite['created']}",
            flush=True,
        )
    if args.tick:
        report["tick"] = service.scheduler_tick()
        print(f"[regression] tick={report['tick']}", flush=True)
    if args.list_suites:
        report["suites"] = service.list_suites()
        print(
            f"[regression] suites={len(report['suites']['items'])}", flush=True
        )
    if args.rotate_holdout_file:
        if not args.suite_id:
            raise SystemExit("--rotate-holdout-file 需要同时提供 --suite-id")
        spec = json.loads(
            Path(args.rotate_holdout_file).read_text(encoding="utf-8")
        )
        cases = spec if isinstance(spec, list) else (spec.get("cases") or [])
        rotated = service.rotate_holdout(
            args.suite_id,
            holdout_cases=cases,
            reason=args.holdout_reason or spec.get("reason") or "",
        )
        report["rotation"] = rotated
        print(
            f"[regression] holdout rotated suite={rotated['suite_id']} "
            f"version={rotated['version']} epoch={rotated['holdout_epoch']} "
            f"archived={rotated['archived_holdout_cases']}",
            flush=True,
        )
    elif args.attribute:
        if not args.suite_id:
            raise SystemExit("--attribute 需要同时提供 --suite-id")
        attribution = service.attribute_experiences(
            args.suite_id,
            reference_run_id=args.reference_run_id,
            experience_ids=args.experience_id or None,
            target_experience_ids=args.target_experience_id or None,
            samples_per_case=(
                args.samples_per_case if args.samples_per_case > 0 else None
            ),
            use_llm=None if not args.no_llm else False,
            max_cards=args.max_cards or None,
            prune_threshold=args.prune_threshold,
            apply_prune=args.apply_prune,
        )
        report["attribution"] = attribution
        print(
            f"[regression] attribution cards={len(attribution['items'])} "
            f"reference_run={attribution['reference_run_id']} "
            f"suggested_retire={attribution['suggested_retire_ids']}",
            flush=True,
        )
    elif args.run_id:
        report["run"] = service.execute_run(args.run_id)
    elif args.suite_id and not args.tick:
        created = service.enqueue_run(
            args.suite_id,
            baseline_run_id=args.baseline_run_id,
            experience_mode=args.experience_mode,
            use_llm=None if not args.no_llm else False,
            apply_rollout=args.apply_rollout,
            experience_ids=args.experience_id or [],
            trigger="cli",
            samples_per_case=(
                args.samples_per_case if args.samples_per_case > 0 else None
            ),
            include_holdout=not args.no_holdout,
            playtest_turns=args.playtest_turns,
        )
        report["queued"] = created
        print(
            f"[regression] queued run={created['run_id']} mode={created['experience_mode']} "
            f"samples={created['payload'].get('samples_per_case')}",
            flush=True,
        )
        if args.execute:
            report["run"] = service.execute_run(created["run_id"])
    if args.run_id or report.get("run"):
        run_info = report.get("run") or {}
        result = run_info.get("result") or {}
        print(
            f"[regression] run={run_info.get('run_id')} status={run_info.get('status')} "
            f"decision={result.get('decision')} reasons={result.get('reasons')}",
            flush=True,
        )
    _write_report(args.out_report, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="叙事质量中台回归长跑")
    parser.add_argument("--suite-file", default="", help="回归集 JSON 文件")
    parser.add_argument("--suite-name", default="")
    parser.add_argument("--description", default="")
    parser.add_argument("--suite-id", type=int, default=0)
    parser.add_argument("--baseline-run-id", type=int, default=None)
    parser.add_argument(
        "--experience-mode", choices=["active", "none"], default="active"
    )
    parser.add_argument("--apply-rollout", action="store_true")
    parser.add_argument("--experience-id", action="append", type=int, default=None)
    parser.add_argument("--no-llm", action="store_true", help="评测只用确定性检查")
    parser.add_argument("--execute", action="store_true", help="入队后同步执行")
    parser.add_argument("--run-id", type=int, default=0)
    parser.add_argument("--tick", action="store_true")
    parser.add_argument("--list-suites", action="store_true")
    parser.add_argument(
        "--samples-per-case",
        type=int,
        default=0,
        help="每条用例独立生成样本数（0=使用配置默认值）",
    )
    parser.add_argument(
        "--no-holdout",
        action="store_true",
        help="本次运行不包含留出集用例",
    )
    parser.add_argument(
        "--playtest-turns",
        type=int,
        default=0,
        help="生成后附带对局试玩的回合数（0=不试玩）",
    )
    parser.add_argument(
        "--rotate-holdout-file",
        default="",
        help="轮换留出集 JSON 文件（需要 --suite-id）",
    )
    parser.add_argument("--holdout-reason", default="")
    parser.add_argument(
        "--attribute",
        action="store_true",
        help="对 active 经验卡执行 leave-one-out 归因",
    )
    parser.add_argument("--reference-run-id", type=int, default=None)
    parser.add_argument(
        "--target-experience-id",
        action="append",
        type=int,
        default=None,
        help="只对指定 active 经验卡做消融（基准集合仍为整包 active）",
    )
    parser.add_argument("--max-cards", type=int, default=0)
    parser.add_argument("--prune-threshold", type=float, default=0.5)
    parser.add_argument("--apply-prune", action="store_true")
    parser.add_argument("--out-report", default="")
    args = parser.parse_args(argv)
    try:
        run(args)
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
