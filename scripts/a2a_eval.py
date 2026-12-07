"""A2A 黄金集回放 / A/B 评测 CLI。

用法：
    python scripts/a2a_eval.py --cases data/a2a/golden/cases.json
    python scripts/a2a_eval.py --cases data/a2a/golden/cases.json \
        --executor package.module:function
    python scripts/a2a_eval.py --cases data/a2a/golden/cases.json \
        --baseline package.module:base --candidate package.module:candidate

executor 约定：接收 A2ACase，返回 dict（status/error_code/output/validator/usage）。
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.a2a_eval_service import (  # noqa: E402
    A2ACase,
    A2AEvalService,
    load_cases,
)


def _load_executor(path: str) -> Callable[[A2ACase], dict[str, Any]]:
    module_name, _, attr = path.partition(":")
    if not module_name or not attr:
        raise SystemExit(f"executor 需要 module:function 格式：{path}")
    module = importlib.import_module(module_name)
    executor = getattr(module, attr, None)
    if executor is None or not callable(executor):
        raise SystemExit(f"找不到可调用的 executor：{path}")
    return executor


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A2A 黄金集回放与 A/B 评测")
    parser.add_argument(
        "--cases",
        default="data/a2a/golden/cases.json",
        help="黄金集 JSON/JSONL 路径",
    )
    parser.add_argument("--executor", help="单次回放：module:function")
    parser.add_argument("--baseline", help="A/B 基线：module:function")
    parser.add_argument("--candidate", help="A/B 候选：module:function")
    parser.add_argument("--min-pass-rate", type=float, default=0.9)
    parser.add_argument("--max-drop", type=float, default=0.05)
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cases = load_cases(args.cases)
    service = A2AEvalService()

    if args.baseline and args.candidate:
        report = service.compare(
            cases,
            _load_executor(args.baseline),
            _load_executor(args.candidate),
            min_pass_rate=args.min_pass_rate,
            max_pass_rate_drop=args.max_drop,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        raise SystemExit(1 if report["regression"] else 0)

    if args.executor:
        report = service.run(cases, _load_executor(args.executor))
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        raise SystemExit(1 if report["failed"] else 0)

    # 未提供 executor：只做黄金集结构检查，不调用 Agent。
    summary = {
        "total": len(cases),
        "tasks": sorted({case.task for case in cases}),
        "tags": sorted({tag for case in cases for tag in case.tags}),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
