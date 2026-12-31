#!/usr/bin/env python3
"""CoC 评测集 CLI：黄金剧本 + 程序化自动玩家 + 红线集 + 30+ 回合状态对账。

用法：
    # 全量（使用当前 .env 模型；真实模型验收请使用 --live）
    .venv/bin/python scripts/coc_eval_suite.py --out data/golden/eval/coc_eval_suite_20261231.json

    # 只跑某条场景
    .venv/bin/python scripts/coc_eval_suite.py --scenario golden_thirteenth_bell --no-red-lines
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CoC 评测集")
    parser.add_argument(
        "--scenario",
        action="append",
        default=None,
        help="只运行指定 scenario id，可重复",
    )
    parser.add_argument("--no-red-lines", action="store_true", help="跳过红线集")
    parser.add_argument("--only-red-lines", action="store_true", help="只运行红线集")
    parser.add_argument(
        "--out",
        default="",
        help="报告输出路径（默认 data/golden/eval/coc_eval_suite_<date>.json）",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="要求真实模型；mock/未配置 key 时直接失败",
    )
    args = parser.parse_args(argv)

    from app.config import settings
    from app.infrastructure.db.session import init_db
    from app.rulesets.coc7e.eval_suite import run_eval_suite

    if args.live:
        if settings.llm_provider == "mock" or not settings.deepseek_api_key:
            print("必须使用真实模型且配置 DEEPSEEK_API_KEY", file=sys.stderr)
            return 2
    init_db()
    scenario_ids = [] if args.only_red_lines else args.scenario
    report = run_eval_suite(
        scenario_ids=scenario_ids,
        include_red_lines=not args.no_red_lines,
    )
    out_path = Path(
        args.out
        or str(
            ROOT
            / "data"
            / "golden"
            / "eval"
            / f"coc_eval_suite_{datetime.now().strftime('%Y%m%d')}.json"
        )
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary = report.get("summary") or {}
    print(
        f"[coc-eval] passed={report.get('passed')} "
        f"scenarios={summary.get('scenarios_passed')}/{summary.get('scenario_count')} "
        f"red_lines={summary.get('red_lines_passed')} "
        f"turns={summary.get('turns_total')} -> {out_path}",
        flush=True,
    )
    if not report.get("passed"):
        for item in report.get("scenarios") or []:
            for failure in item.get("failures") or []:
                print(
                    f"  [scenario {item.get('scenario_id')}] {failure.get('code')}: {failure.get('message')}",
                    flush=True,
                )
        red = report.get("red_lines") or {}
        for issue in (red.get("issues") or [])[:20]:
            print(
                f"  [red-line {issue.get('probe_id')}] {issue.get('code')}: {issue.get('message')}",
                flush=True,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
