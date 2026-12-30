"""UI/端到端自动验收运行器：按需启动既有 E2E 脚本并把报告送入测试中台。

- 默认 mock 模型，避免自动验收消耗真实模型额度；可显式传 mock=False 走真实配置；
- 子进程使用独立临时数据库，不污染当前房间数据；
- 结果写入 data/e2e/modes_*.json，供 non_narrative_eval_platform 读取。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "e2e"


def _report_summary(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    runs = [item for item in (data.get("runs") or []) if isinstance(item, dict)]
    passed = bool(runs) and all(
        bool(run.get("completed"))
        and not run.get("error")
        and all(bool(value) for value in (run.get("checks") or {}).values())
        for run in runs
    )
    return {
        "path": str(path),
        "provider": data.get("provider") or "",
        "scenario": data.get("scenario") or "",
        "runs": len(runs),
        "modes": [str(run.get("mode") or "") for run in runs],
        "passed": passed,
        "checks": {
            f"{run.get('mode') or 'run'}#{index + 1}": bool(run.get("completed"))
            and all(bool(value) for value in (run.get("checks") or {}).values())
            for index, run in enumerate(runs)
        },
        "errors": [
            str(run.get("error"))
            for run in runs
            if run.get("error")
        ][:5],
    }


def latest_report(out_dir: Path | None = None) -> dict[str, Any]:
    directory = out_dir or DEFAULT_OUT
    files = sorted(
        directory.glob("modes_*.json"), key=lambda item: item.stat().st_mtime
    )
    if not files:
        return {}
    return _report_summary(files[-1])


def run_ui_e2e(
    *,
    mock: bool = True,
    scenario: str = "custom",
    timeout_seconds: int = 300,
    out_dir: Path | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    directory = out_dir or DEFAULT_OUT
    directory.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "e2e_modes.py"),
        "--scenario",
        scenario,
        "--out",
        str(directory),
    ]
    if mock:
        cmd.append("--mock")
    started = time.perf_counter()
    before = {path.name for path in directory.glob("modes_*.json")}
    call = runner or subprocess.run
    completed = call(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=max(10, int(timeout_seconds or 300)),
    )
    new_files = sorted(
        [
            path
            for path in directory.glob("modes_*.json")
            if path.name not in before
        ],
        key=lambda item: item.stat().st_mtime,
    )
    report_path = new_files[-1] if new_files else None
    report = _report_summary(report_path) if report_path is not None else {}
    return {
        "schema_version": "ui_e2e_run.v1",
        "ran": True,
        "mock": bool(mock),
        "scenario": scenario,
        "returncode": int(getattr(completed, "returncode", -1)),
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "passed": bool(report.get("passed"))
        and int(getattr(completed, "returncode", -1)) == 0,
        "report_path": str(report_path) if report_path is not None else "",
        "report": report,
        "stderr_tail": str(getattr(completed, "stderr", "") or "")[-500:],
    }


def run_browser_smoke(
    *,
    base_url: str = "http://127.0.0.1:8900",
    out_path: Path | None = None,
    timeout_seconds: int = 120,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """真实浏览器冒烟：用 playwright-core + 本地 Chromium 检查首页、中台与移动布局。"""
    import os

    output = out_path or (
        ROOT / "data" / "golden" / "eval" / "ui_browser_smoke.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    if not env.get("NODE_PATH"):
        try:
            env["NODE_PATH"] = subprocess.check_output(
                ["npm", "root", "-g"], text=True, timeout=20
            ).strip()
        except Exception:  # noqa: BLE001
            pass
    cmd = [
        "node",
        str(ROOT / "scripts" / "ui_browser_smoke.cjs"),
        str(base_url or "http://127.0.0.1:8900"),
        str(output),
    ]
    started = time.perf_counter()
    call = runner or subprocess.run
    completed = call(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=max(10, int(timeout_seconds or 120)),
    )
    report: dict[str, Any] = {}
    try:
        report = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    return {
        "schema_version": "ui_browser_smoke_run.v1",
        "ran": True,
        "base_url": str(base_url or ""),
        "returncode": int(getattr(completed, "returncode", -1)),
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "passed": bool(report.get("passed"))
        and int(getattr(completed, "returncode", -1)) == 0,
        "report_path": str(output),
        "report": report,
        "stderr_tail": str(getattr(completed, "stderr", "") or "")[-500:],
    }
