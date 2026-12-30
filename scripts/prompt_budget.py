"""汇总 TurnSnapshot 里的 prompt 分段预算，定位每一层上下文最贵。

用法：
    python scripts/prompt_budget.py
    python scripts/prompt_budget.py --database-url mysql+pymysql://user:pass@host/trpg_test --limit 200
    python scripts/prompt_budget.py --json

说明：
- 只读 MySQL 的 turn_snapshot；
- 数值是启发式估算（中文约 1 token/字，非中文约 4 字符/token），
  用于找瓶颈，不作为计费依据。
"""

from __future__ import annotations

import argparse
import json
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


def _load_payloads(database_url: str, limit: int) -> list[dict[str, Any]]:
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import SQLAlchemyError

    if not str(database_url).startswith("mysql"):
        raise RuntimeError("prompt_budget 只支持 MySQL（禁止 SQLite）")
    engine = create_engine(database_url, future=True)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "select payload_json from turn_snapshot "
                    "order by id desc limit :limit"
                ),
                {"limit": max(1, limit)},
            ).fetchall()
    except SQLAlchemyError:
        return []
    finally:
        engine.dispose()
    payloads: list[dict[str, Any]] = []
    for (raw,) in rows:
        if isinstance(raw, dict):
            payloads.append(raw)
            continue
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            payloads.append(parsed)
    return payloads


def _print_report(urls: list[str], summary: dict[str, Any]) -> None:
    print("# prompt budget")
    print(f"db: {', '.join(str(url) for url in urls) or '-'}")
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
        "--database-url",
        action="append",
        default=[],
        help="MySQL 数据库连接串；可重复。默认取 DATABASE_URL",
    )
    parser.add_argument("--db", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.db:
        raise SystemExit("已禁用 SQLite 读取；请改用 --database-url 指定 MySQL 连接串。")
    if args.database_url:
        urls = list(args.database_url)
    else:
        from scripts.acceptance_db import runtime_mysql_url

        urls = [runtime_mysql_url()]
    payloads: list[dict[str, Any]] = []
    for url in urls:
        payloads.extend(_load_payloads(url, args.limit))
    summary = summarize_snapshots(payloads)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_report(urls, summary)


if __name__ == "__main__":
    main()
