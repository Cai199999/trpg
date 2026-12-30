#!/usr/bin/env python3
"""飞轮基线新鲜度与阈值校准报告（只读，不修改基线/阈值）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="飞轮基线校准与新鲜度报告")
    parser.add_argument(
        "--baseline-dir",
        default="",
        help="基线目录；默认 data/golden/flywheel",
    )
    parser.add_argument("--json-out", default="", help="报告 JSON 输出路径")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="存在过期/缺失/mock/硬门槛失败/样本不足时返回 1",
    )
    args = parser.parse_args(argv)
    from app.application.flywheel_calibration_service import calibrate_baselines

    report = calibrate_baselines(
        baseline_dir=Path(args.baseline_dir) if args.baseline_dir else None
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
        print(f"[calibration] {report['summary']} -> {target}")
    else:
        print(text)
    if args.strict:
        summary = report["summary"]
        if (
            summary["missing"]
            or summary["invalid"]
            or summary["stale"]
            or summary["mock"]
            or summary["hard_gate_failed"]
            or summary["below_min_samples"]
        ):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
