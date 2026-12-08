"""未分类行动聚类与候选意图类别提议。

用法：
    python scripts/intent_clusters.py --dir data/eval --limit 100
    python scripts/intent_clusters.py --db data/eval/xxx.db --no-llm

只读分析，不自动注册类别；结果供人工确认。
"""

from __future__ import annotations

import argparse
import glob
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.intent_cluster_service import (  # noqa: E402
    extract_unclassified_actions,
    propose_categories,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="未分类意图聚类")
    parser.add_argument("--dir", default=str(ROOT / "data" / "eval"))
    parser.add_argument("--db", action="append", default=[])
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument(
        "--max-dbs", type=int, default=0, help="只取最近 N 个库；0 表示全部"
    )
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument(
        "--out", default=str(ROOT / "data" / "eval" / "intent_clusters.json")
    )
    return parser.parse_args()


def _db_paths(args: argparse.Namespace) -> list[Path]:
    if args.db:
        return [Path(item) for item in args.db]
    paths = [Path(item) for item in sorted(glob.glob(f"{args.dir}/*.db"))]
    return paths[-args.max_dbs :] if args.max_dbs else paths


def _load_payloads(paths: list[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    payloads: list[dict[str, Any]] = []
    loaded: list[str] = []
    for path in paths:
        if not path.exists():
            continue
        try:
            con = sqlite3.connect(path)
            con.row_factory = sqlite3.Row
            rows = con.execute("select payload_json from turn_snapshot").fetchall()
            for row in rows:
                try:
                    payloads.append(json.loads(row["payload_json"] or "{}"))
                except json.JSONDecodeError:
                    continue
            loaded.append(str(path))
        except sqlite3.Error:
            continue
    return payloads, loaded


def main() -> int:
    args = parse_args()
    paths = _db_paths(args)
    payloads, loaded = _load_payloads(paths)
    actions = extract_unclassified_actions(payloads, limit=args.limit)
    proposal = (
        {"status": "skipped", "candidates": [], "usage": {}}
        if args.no_llm
        else propose_categories(actions)
    )
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "databases": loaded,
        "snapshot_count": len(payloads),
        "unclassified_actions": actions,
        "unclassified_total": sum(item["count"] for item in actions),
        **proposal,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("# 未分类意图聚类")
    print(f"- 数据库：{len(loaded)} 个，快照：{len(payloads)}")
    print(f"- 未分类行动：{len(actions)} 种，共 " f"{report['unclassified_total']} 次")
    print(f"- 状态：{report['status']}")
    if report["candidates"]:
        print("\n| 候选类别 | 说明 | 例子 |")
        print("| --- | --- | --- |")
        for item in report["candidates"]:
            examples = "；".join(item.get("examples") or [])[:80]
            print(f"| {item['name']} | {item['description'][:60]} | {examples} |")
    else:
        print("- 没有提出候选类别。")
    if report.get("note"):
        print(f"- 备注：{report['note']}")
    print(f"\n[clusters] report={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
