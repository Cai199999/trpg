#!/usr/bin/env python3
"""MySQL binlog 观测与在线清理守卫（trpg-agent）。

背景：共享 MySQL 开启 row-based binlog 且保留 3 天；trpg-agent 的历史测试/验收
与后台线程空转写整行 JSON 会放大 binlog，长期可能占满宿主磁盘。本脚本提供
不中断 MySQL、不改变业务数据与连接使用的在线处理入口：

1. 观测（默认/--check）
   - 通过 `docker exec` 只读列出 MySQL 容器 `/var/lib/mysql/binlog.*` 文件；
   - 统计文件数、总大小、宿主根分区剩余空间，可选采样增长速率；
   - 输出安全清理计划（dry-run）。

2. 在线清理（--purge，默认 dry-run；必须显式加 --execute 才执行）
   - 只保留最新 N 个 binlog（默认 3 个），使用标准在线语句
     `PURGE BINARY LOGS TO '<keep-first>'`；
   - 不重启 MySQL、不删除数据表、不改业务数据，执行时现有连接可继续使用；
   - 需要目标容器内存在 `MYSQL_ROOT_PASSWORD`（官方 MySQL 容器自带），
     脚本不会打印密码。

常用：
    python scripts/binlog_guard.py --check --sample-seconds 15
    python scripts/binlog_guard.py --purge --keep-last 3
    python scripts/binlog_guard.py --purge --keep-last 3 --execute
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTAINER = "geo-mysql"
BINLOG_NAME_RE = re.compile(r"^binlog\.[0-9]+$")


@dataclass(frozen=True)
class BinlogFile:
    name: str
    size_bytes: int
    mtime: int


@dataclass(frozen=True)
class PurgePlan:
    target: str
    delete_names: tuple[str, ...]
    keep_names: tuple[str, ...]
    freed_bytes: int

    @property
    def sql(self) -> str:
        return f"PURGE BINARY LOGS TO '{self.target}'"


def parse_binlog_files(raw: str) -> list[BinlogFile]:
    """解析容器内 `stat -c '%n %s %Y'` 输出，按文件名（序号）升序。"""
    result: list[BinlogFile] = []
    for line in str(raw or "").splitlines():
        parts = line.strip().split()
        if len(parts) < 3:
            continue
        name = Path(parts[0]).name
        if not BINLOG_NAME_RE.match(name):
            continue
        try:
            size = int(parts[1])
            mtime = int(float(parts[2]))
        except ValueError:
            continue
        result.append(BinlogFile(name=name, size_bytes=size, mtime=mtime))
    result.sort(key=lambda item: item.name)
    return result


def build_purge_plan(
    files: Iterable[BinlogFile], *, keep_last: int = 3
) -> PurgePlan | None:
    """计算在线清理计划：保留最新 keep_last 个，清理更早文件。"""
    keep = int(keep_last)
    if keep < 1:
        raise ValueError("keep_last 必须 >= 1（至少保留当前正在写入的 binlog）")
    ordered = sorted(files, key=lambda item: item.name)
    if len(ordered) <= keep:
        return None
    keep_files = ordered[-keep:]
    delete_files = ordered[:-keep]
    target = keep_files[0].name
    if not BINLOG_NAME_RE.match(target):
        raise ValueError(f"非法 binlog 文件名：{target}")
    return PurgePlan(
        target=target,
        delete_names=tuple(item.name for item in delete_files),
        keep_names=tuple(item.name for item in keep_files),
        freed_bytes=sum(item.size_bytes for item in delete_files),
    )


def _human_bytes(size: int | float) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TB"


def _run_readonly(container: str, command: str) -> str:
    result = subprocess.run(
        ["docker", "exec", container, "sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"docker exec 只读查询失败（container={container}）："
            f"{result.stderr.strip()[:300]}"
        )
    return result.stdout


def list_binlogs(container: str = DEFAULT_CONTAINER) -> list[BinlogFile]:
    raw = _run_readonly(
        container,
        "for f in /var/lib/mysql/binlog.[0-9]*; do "
        "[ -e \"$f\" ] && stat -c '%n %s %Y' \"$f\"; done",
    )
    return parse_binlog_files(raw)


def _db_time(container: str) -> str:
    raw = _run_readonly(
        container,
        "MYSQL_PWD=\"$MYSQL_ROOT_PASSWORD\" mysql -uroot -N -B "
        "-e 'SELECT NOW()'",
    )
    return raw.strip()


def _execute_purge(container: str, plan: PurgePlan) -> None:
    if not BINLOG_NAME_RE.match(plan.target):
        raise RuntimeError("拒绝执行：binlog 目标名非法")
    shell = (
        "MYSQL_PWD=\"$MYSQL_ROOT_PASSWORD\" mysql -uroot -N -B "
        f"-e \"{plan.sql}\""
    )
    result = subprocess.run(
        ["docker", "exec", container, "sh", "-c", shell],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "PURGE BINARY LOGS 执行失败："
            + (result.stderr.strip() or result.stdout.strip())[:500]
        )
    _db_time(container)  # 验证 MySQL 仍可正常响应（不改变数据）。


def _build_report(container: str, sample_seconds: float) -> dict:
    files = list_binlogs(container)
    total = sum(item.size_bytes for item in files)
    disk = shutil.disk_usage("/")
    plan = build_purge_plan(files, keep_last=3)
    report: dict = {
        "container": container,
        "binlog_count": len(files),
        "binlog_total_bytes": total,
        "binlog_total_human": _human_bytes(total),
        "disk_free_bytes": int(disk.free),
        "disk_free_human": _human_bytes(disk.free),
        "plan_keep_last_3": (
            {
                "target": plan.target,
                "delete_names": list(plan.delete_names),
                "keep_names": list(plan.keep_names),
                "freed_bytes": plan.freed_bytes,
                "freed_human": _human_bytes(plan.freed_bytes),
                "sql": plan.sql,
            }
            if plan is not None
            else None
        ),
    }
    if files:
        report["oldest"] = files[0].name
        report["newest"] = files[-1].name
    if sample_seconds > 0:
        time.sleep(sample_seconds)
        after = list_binlogs(container)
        delta = sum(item.size_bytes for item in after) - total
        rate_bytes_per_min = (
            max(0.0, delta) / max(0.001, sample_seconds) * 60.0
        )
        report["sample_seconds"] = sample_seconds
        report["growth_bytes"] = delta
        report["growth_bytes_per_min"] = round(rate_bytes_per_min, 1)
        report["growth_human_per_day"] = _human_bytes(
            rate_bytes_per_min * 60.0 * 24.0
        )
        if rate_bytes_per_min > 0:
            report["hours_until_disk_full_at_current_rate"] = round(
                disk.free / (rate_bytes_per_min * 60.0), 2
            )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="trpg-agent MySQL binlog 只读观测与在线清理守卫"
    )
    parser.add_argument("--container", default=DEFAULT_CONTAINER)
    parser.add_argument(
        "--check",
        action="store_true",
        help="只读观测 binlog 文件、磁盘余量与增长速率（默认动作）",
    )
    parser.add_argument(
        "--sample-seconds",
        type=float,
        default=0.0,
        help="--check 时采样 binlog 增长速率的秒数（默认 0 不等待）",
    )
    parser.add_argument(
        "--purge",
        action="store_true",
        help="计算并（加 --execute 后）执行在线 PURGE BINARY LOGS",
    )
    parser.add_argument(
        "--keep-last",
        type=int,
        default=3,
        help="清理时保留最新 N 个 binlog 文件（默认 3）",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="真正执行清理；不加时为 dry-run，仅打印计划",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 输出观测结果",
    )
    args = parser.parse_args(argv)

    try:
        if args.purge:
            files = list_binlogs(args.container)
            plan = build_purge_plan(files, keep_last=args.keep_last)
            if plan is None:
                print(
                    f"[binlog-guard] {args.container}: 只有 {len(files)} 个 binlog，"
                    f"<= keep_last={args.keep_last}，无需清理。"
                )
                return 0
            print(
                f"[binlog-guard] 在线清理计划（container={args.container}，"
                f"keep_last={args.keep_last}）："
            )
            print(f"  SQL: {plan.sql}")
            print(
                f"  将清理 {len(plan.delete_names)} 个文件，"
                f"预计释放 {_human_bytes(plan.freed_bytes)}："
            )
            for name in plan.delete_names:
                print(f"    - {name}")
            print("  保留文件：" + ", ".join(plan.keep_names))
            if not args.execute:
                print(
                    "[binlog-guard] dry-run 完成；确认无误后追加 --execute "
                    "执行在线清理（不重启 MySQL、不影响业务连接）。"
                )
                return 0
            _execute_purge(args.container, plan)
            after = list_binlogs(args.container)
            print(
                f"[binlog-guard] 清理完成；现存 binlog {len(after)} 个，"
                f"总计 {_human_bytes(sum(item.size_bytes for item in after))}。"
            )
            return 0

        report = _build_report(args.container, args.sample_seconds)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(
                f"[binlog-guard] container={report['container']} "
                f"binlog={report['binlog_count']} 个 / "
                f"{report['binlog_total_human']}；宿主磁盘剩余 "
                f"{report['disk_free_human']}"
            )
            if report.get("oldest"):
                print(
                    f"  范围：{report['oldest']} -> {report['newest']}"
                )
            if "growth_bytes_per_min" in report:
                print(
                    f"  采样 {report['sample_seconds']}s 增长 "
                    f"{_human_bytes(report['growth_bytes'])}"
                    f"（{report['growth_bytes_per_min']} B/min，"
                    f"约 {report['growth_human_per_day']}/天"
                    f"，按当前速率可用 "
                    f"{report.get('hours_until_disk_full_at_current_rate', '∞')}h）"
                )
            plan = report.get("plan_keep_last_3")
            if plan:
                print(
                    f"  建议清理（dry-run，keep_last=3）：保留 "
                    f"{', '.join(plan['keep_names'])}，预计释放 "
                    f"{plan['freed_human']}；执行："
                    "python scripts/binlog_guard.py --purge --keep-last 3 --execute"
                )
            else:
                print("  binlog 数量较少，无需清理。")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[binlog-guard] 失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
