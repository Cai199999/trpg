#!/usr/bin/env python3
"""真实 E2E 评测入口。

每次运行重建 MySQL 测试库结构（MYSQL_TEST_URL）；报告写入 `data/eval/`。

用法：
    python scripts/eval_e2e.py --mock
    python scripts/eval_e2e.py --repeats 2
    python scripts/eval_e2e.py --scenario coc --scenario dnd --repeats 3

不传 `--mock` 时沿用 `.env` 的 LLM 配置（当前为 DeepSeek）。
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
    parser = argparse.ArgumentParser(description="trpg-agent 真实 E2E 评测")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="使用确定性 Mock LLM（不消耗 API）",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="覆盖 LLM_PROVIDER，例如 mock / openai_compatible",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="每个场景重复局数，默认 1",
    )
    parser.add_argument(
        "--scenario",
        action="append",
        choices=["custom", "coc", "dnd"],
        help="只跑指定场景，可重复传入；默认全部",
    )
    parser.add_argument(
        "--out",
        default=str(ROOT / "data" / "eval"),
        help="报告输出目录",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

    configure_mysql_env()
    os.environ.setdefault("TEST_ROOM_LIMIT", "50")
    if args.mock:
        os.environ["LLM_PROVIDER"] = "mock"
    elif args.provider:
        os.environ["LLM_PROVIDER"] = args.provider
    reset_mysql_schema()

    # 必须在设置环境变量后再导入应用模块，保证 settings 指向评测库与指定 provider。
    from app.application.eval_service import (  # noqa: E402
        EvalRunner,
        SCENARIOS,
        report_markdown,
    )
    from app.config import settings  # noqa: E402
    from app.infrastructure.db.session import init_db  # noqa: E402

    if settings.llm_provider != "mock" and not settings.deepseek_api_key:
        print("未配置 DEEPSEEK_API_KEY；可使用 --mock 先跑确定性评测。")
        return 2

    init_db()
    selected = (
        [scenario for scenario in SCENARIOS if scenario.key in args.scenario]
        if args.scenario
        else list(SCENARIOS)
    )
    print(
        f"[eval] provider={settings.llm_provider} model={settings.deepseek_model} "
        f"db=mysql:trpg_test scenarios={[s.key for s in selected]} "
        f"repeats={args.repeats}",
        flush=True,
    )
    runner = EvalRunner()
    report = runner.run(
        selected,
        repeats=args.repeats,
        progress=lambda message: print(f"[eval] {message}", flush=True),
    )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"e2e_{settings.llm_provider}_{timestamp}"
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    markdown = report_markdown(report)
    md_path.write_text(markdown, encoding="utf-8")

    print(markdown)
    print(f"[eval] JSON: {json_path}")
    print(f"[eval] Markdown: {md_path}")
    return 1 if (report["summary"]["errors"] or report["summary"]["llm_errors"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
