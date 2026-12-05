"""汇总 TurnSnapshot 里的 prompt 分段预算，定位每一层上下文最贵。

用法：
    python scripts/prompt_budget.py
    python scripts/prompt_budget.py --db data/trpg_coc.db --limit 200
    python scripts/prompt_budget.py --json

说明：
- 只读 SQLite 的 turn_snapshot；MySQL 迁移后需要换连接层；
- 数值是启发式估算（中文约 1 token/字，非中文约 4 字符/token），
  用于找瓶颈，不作为计费依据。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any


def _flatten_sections(sections: dict[str, Any] | None) -> dict[str, int]:
    """把 {"system": {...}, "context": {...}} 展平成带前缀的字段。"""
    flat: dict[str, int] = {}
    if not isinstance(sections, dict):
        return flat
    for group_name in ("system", "context"):
        group = sections.get(group_name) or {}
        if not isinstance(group, dict):
            continue
        for key, value in group.items():
            if isinstance(value, (int, float)):
                flat[f"{group_name}.{key}"] = int(value)
    return flat


def summarize_snapshots(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    """把快照 payload 压成按阶段的预算汇总。"""
    phases: dict[str, dict[str, Any]] = {}
    actual_prompt_tokens: list[int] = []
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        extra = payload.get("extra") or {}
        usage = extra.get("usage") or {}
        if isinstance(usage, dict) and usage.get("prompt_tokens"):
            actual_prompt_tokens.append(int(usage["prompt_tokens"]))
        groups = extra.get("prompt_sections") or {}
        if not isinstance(groups, dict):
            continue
        for phase, sections in groups.items():
            if not isinstance(sections, dict):
                continue
            slot = phases.setdefault(
                phase,
                {
                    "calls": 0,
                    "estimated_total": 0,
                    "sections": Counter(),
                },
            )
            flat = _flatten_sections(sections)
            estimate = sections.get("estimated_total")
            if not isinstance(estimate, (int, float)):
                estimate = sum(flat.values())
            slot["calls"] += 1
            slot["estimated_total"] += int(estimate)
            slot["sections"].update(flat)

    summarized_phases: dict[str, Any] = {}
    for phase, slot in phases.items():
        calls = slot["calls"] or 1
        average_sections = {
            key: round(value / calls, 1)
            for key, value in slot["sections"].most_common()
        }
        summarized_phases[phase] = {
            "calls": slot["calls"],
            "avg_estimated_total": round(slot["estimated_total"] / calls, 1),
            "avg_sections": average_sections,
        }
    return {
        "samples": len(payloads),
        "actual_prompt_tokens_avg": (
            round(sum(actual_prompt_tokens) / len(actual_prompt_tokens), 1)
            if actual_prompt_tokens
            else None
        ),
        "phases": summarized_phases,
    }


def _load_payloads(path: Path, limit: int) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute(
            "select payload_json from turn_snapshot order by id desc limit ?",
            (max(1, limit),),
        ).fetchall()
    except sqlite3.DatabaseError:
        return []
    finally:
        connection.close()
    payloads: list[dict[str, Any]] = []
    for (raw,) in rows:
        try:
            payloads.append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    return payloads


def _print_report(paths: list[Path], summary: dict[str, Any]) -> None:
    print("# prompt budget")
    print(f"db: {', '.join(str(path) for path in paths) or '-'}")
    print(
        f"samples: {summary['samples']} | "
        f"actual_prompt_tokens_avg: {summary['actual_prompt_tokens_avg'] or '-'}"
    )
    if not summary["phases"]:
        print("无 prompt_sections 样本；先跑一局真实模型或 Mock 行动。")
        return
    print("")
    print("| phase | calls | avg estimated tokens | top sections |")
    print("| --- | --- | --- | --- |")
    for phase, data in summary["phases"].items():
        top = list((data["avg_sections"] or {}).items())[:6]
        sections_text = "、".join(f"{key}={value}" for key, value in top)
        print(
            f"| {phase} | {data['calls']} | {data['avg_estimated_total']} | "
            f"{sections_text} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db",
        action="append",
        default=[],
        help="SQLite 数据库路径；可重复。默认扫描 data/trpg*.db",
    )
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    paths = [Path(item) for item in args.db] or sorted(Path("data").glob("trpg*.db"))
    payloads: list[dict[str, Any]] = []
    for path in paths:
        payloads.extend(_load_payloads(path, args.limit))
    summary = summarize_snapshots(payloads)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_report(paths, summary)


if __name__ == "__main__":
    main()
