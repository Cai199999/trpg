#!/usr/bin/env python3
"""真实模型飞轮基线刷新入口（四档故事 + Agent 子飞轮）。

默认要求真实模型（由被调用的基线脚本校验），并强制每个新房间样本数
不低于 `flywheel_baseline_min_samples`（默认 4）；可用 `--dry-run` 只查看命令。
只做编排与报告，不修改阈值本身；完成后调用校准服务输出新鲜度/阈值建议。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STORY_TARGETS = ("story_30", "story_45", "story_60", "story_long")
AGENT_TARGETS = ("agent_story", "agent_host", "agent_kp", "agent_ai_player")
ALL_TARGETS = (*STORY_TARGETS, *AGENT_TARGETS)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="飞轮基线真实模型刷新入口")
    parser.add_argument(
        "--target",
        action="append",
        choices=[*ALL_TARGETS, "all"],
        default=None,
        help="刷新目标，可重复；默认 all",
    )
    parser.add_argument(
        "--rooms",
        type=int,
        default=0,
        help="覆盖每个新房间目标的样本数；0 表示按档位配置与最小样本自动决定",
    )
    parser.add_argument(
        "--allow-below-min-samples",
        action="store_true",
        help="允许样本数低于 flywheel_baseline_min_samples（仅链路/调试）",
    )
    parser.add_argument(
        "--out-dir",
        default=str(ROOT / "data" / "golden" / "flywheel"),
        help="基线输出目录",
    )
    parser.add_argument("--dry-run", action="store_true", help="只输出计划，不调用模型")
    parser.add_argument("--json-out", default="", help="刷新报告输出路径")
    return parser.parse_args(argv)


def _normalize_targets(raw: list[str] | None) -> list[str]:
    if not raw or "all" in raw:
        return list(ALL_TARGETS)
    selected = [item for item in ALL_TARGETS if item in set(raw)]
    return selected


def _story_inputs(out_dir: Path) -> list[Path]:
    return [out_dir / f"v4_{tier}.json" for tier in STORY_TARGETS]


def build_refresh_plan(
    args: argparse.Namespace,
    *,
    min_samples: int | None = None,
) -> tuple[dict[str, Any], list[str]]:
    from app.config import settings
    from app.domain.story_flywheel import get_tier_config

    min_required = int(
        min_samples
        if min_samples is not None
        else getattr(settings, "flywheel_baseline_min_samples", 4) or 4
    )
    out_dir = Path(args.out_dir).resolve()
    targets = _normalize_targets(args.target)
    errors: list[str] = []
    steps: list[dict[str, Any]] = []

    def resolved_rooms(default_rooms: int, label: str) -> int:
        if args.rooms and int(args.rooms) > 0:
            rooms = int(args.rooms)
            if rooms < min_required and not args.allow_below_min_samples:
                errors.append(
                    f"{label} 请求样本数 {rooms} 低于最小样本 {min_required}；"
                    "请提高 --rooms 或显式加 --allow-below-min-samples"
                )
            return rooms
        if args.allow_below_min_samples:
            return max(1, int(default_rooms))
        return max(int(default_rooms), min_required)

    for tier in STORY_TARGETS:
        if tier not in targets:
            continue
        config = get_tier_config(tier)
        rooms = resolved_rooms(int(config.get("samples") or 1), tier)
        out_path = out_dir / f"v4_{tier}.json"
        steps.append(
            {
                "target": tier,
                "rooms": rooms,
                "outputs": [str(out_path)],
                "command": [
                    sys.executable,
                    str(ROOT / "scripts" / "story_tier_baseline.py"),
                    "--tier",
                    tier,
                    "--rooms",
                    str(rooms),
                    "--out",
                    str(out_path),
                ],
            }
        )

    split_targets = [item for item in ("agent_story", "agent_host") if item in targets]
    if split_targets:
        story_inputs = _story_inputs(out_dir)
        command = [
            sys.executable,
            str(ROOT / "scripts" / "story_agent_split_baseline.py"),
            "--out-dir",
            str(out_dir),
        ]
        for path in story_inputs:
            command.extend(["--input", str(path)])
        steps.append(
            {
                "target": "agent_story+agent_host",
                "rooms": None,
                "depends_on": [str(path) for path in story_inputs],
                "outputs": [
                    str(out_dir / "agent_story.json"),
                    str(out_dir / "agent_host.json"),
                ],
                "command": command,
            }
        )

    if "agent_kp" in targets:
        story_inputs = _story_inputs(out_dir)
        command = [
            sys.executable,
            str(ROOT / "scripts" / "agent_flywheel_baseline.py"),
            "--agent",
            "kp_agent",
            "--inputs",
            *[str(path) for path in story_inputs],
            "--out",
            str(out_dir / "agent_kp.json"),
        ]
        steps.append(
            {
                "target": "agent_kp",
                "rooms": None,
                "depends_on": [str(path) for path in story_inputs],
                "outputs": [str(out_dir / "agent_kp.json")],
                "command": command,
            }
        )

    if "agent_ai_player" in targets:
        rooms = resolved_rooms(1, "agent_ai_player")
        out_path = out_dir / "agent_ai_player.json"
        steps.append(
            {
                "target": "agent_ai_player",
                "rooms": rooms,
                "outputs": [str(out_path)],
                "command": [
                    sys.executable,
                    str(ROOT / "scripts" / "agent_flywheel_baseline.py"),
                    "--agent",
                    "ai_player_agent",
                    "--rooms",
                    str(rooms),
                    "--out",
                    str(out_path),
                ],
            }
        )

    plan = {
        "out_dir": str(out_dir),
        "targets": targets,
        "min_samples": min_required,
        "allow_below_min_samples": bool(args.allow_below_min_samples),
        "steps": steps,
        "errors": errors,
    }
    return plan, errors


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    plan, errors = build_refresh_plan(args)
    if errors:
        print("[refresh] 计划无效：\n- " + "\n- ".join(errors))
        return 2
    report: dict[str, Any] = {
        "schema_version": "flywheel_baseline_refresh.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dry_run": bool(args.dry_run),
        "plan": plan,
        "results": [],
    }
    if args.dry_run:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.json_out:
            target = Path(args.json_out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return 0

    from app.config import settings

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("[refresh] 真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝刷新")
        return 2
    failed = False
    for step in plan["steps"]:
        for dep in step.get("depends_on") or []:
            if not Path(dep).exists():
                print(f"[refresh] 缺少依赖输入：{dep}")
                failed = True
        if failed:
            break
        started = time.perf_counter()
        print(f"[refresh] {step['target']} ...", flush=True)
        proc = subprocess.run(step["command"], cwd=str(ROOT), text=True)
        results = report["results"]
        results.append(
            {
                "target": step["target"],
                "returncode": proc.returncode,
                "duration_s": round(time.perf_counter() - started, 1),
                "outputs": step["outputs"],
            }
        )
        if proc.returncode not in (0,):
            failed = True
            print(f"[refresh] {step['target']} 失败：returncode={proc.returncode}")
            break
    try:
        from app.application.flywheel_calibration_service import (
            calibrate_baselines,
        )

        calibration_files: list[Path] = []
        for step in plan["steps"]:
            for output in step.get("outputs") or []:
                path = Path(output)
                if path not in calibration_files:
                    calibration_files.append(path)
        calibration = calibrate_baselines(
            baseline_dir=Path(plan["out_dir"]),
            files=calibration_files or None,
        )
        report["calibration_summary"] = calibration["summary"]
        report["threshold_reviews"] = calibration["threshold_reviews"]
    except Exception as exc:  # noqa: BLE001
        report["calibration_error"] = str(exc)
    report["passed"] = not failed
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
