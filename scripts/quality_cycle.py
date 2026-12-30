#!/usr/bin/env python3
"""质量中台周期任务：调优分析/安全应用、非叙事汇总、可选 E2E 与浏览器冒烟。

用于 CI/定时任务与本地巡检；默认只输出报告，不阻断；加 --strict 时对
告警/失败返回非零退出码。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="质量中台周期任务")
    parser.add_argument(
        "--out",
        default=str(ROOT / "data" / "golden" / "eval" / "quality_cycle_latest.json"),
    )
    parser.add_argument("--apply-safe", action="store_true")
    parser.add_argument("--run-e2e-mock", action="store_true")
    parser.add_argument("--run-browser-smoke", action="store_true")
    parser.add_argument("--base-url", default="http://127.0.0.1:8900")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)

    from app.application.non_narrative_eval_platform import (
        NonNarrativeEvaluationPlatform,
    )
    from app.application.quality_tuning_service import analyze, apply_safe
    from app.application.ui_e2e_service import run_browser_smoke, run_ui_e2e

    report: dict = {
        "schema_version": "quality_cycle.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tuning": analyze(),
        "non_narrative": NonNarrativeEvaluationPlatform().summary(),
    }
    if args.apply_safe:
        report["tuning_apply"] = apply_safe()
    if args.run_e2e_mock:
        report["e2e_mock"] = run_ui_e2e(mock=True, scenario="custom")
    if args.run_browser_smoke:
        report["browser_smoke"] = run_browser_smoke(base_url=args.base_url)
    failures: list[str] = []
    if int((report.get("non_narrative") or {}).get("attention_count") or 0) > 0:
        failures.append("non_narrative_attention")
    if args.run_e2e_mock and not (report.get("e2e_mock") or {}).get("passed"):
        failures.append("e2e_mock_failed")
    if args.run_browser_smoke and not (report.get("browser_smoke") or {}).get("passed"):
        failures.append("browser_smoke_failed")
    report["failures"] = failures
    report["passed"] = not failures
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "passed": report["passed"],
                "failures": failures,
                "proposals": len((report["tuning"] or {}).get("proposals") or []),
                "out": str(output),
            },
            ensure_ascii=False,
        )
    )
    if args.strict and failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
