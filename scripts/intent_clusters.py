"""未分类行动聚类与候选意图类别提议。

用法：
    python scripts/intent_clusters.py --limit 100
    python scripts/intent_clusters.py --database-url mysql+pymysql://user:pass@host/trpg_test --no-llm

只读分析，不自动注册类别；结果供人工确认。
"""

from __future__ import annotations

import argparse
import json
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
    parser.add_argument(
        "--database-url",
        action="append",
        default=[],
        help="MySQL 数据库连接串，可重复；默认取 DATABASE_URL",
    )
    parser.add_argument("--db", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument(
        "--out", default=str(ROOT / "data" / "eval" / "intent_clusters.json")
    )
    return parser.parse_args()


def _load_payloads(urls: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import SQLAlchemyError

    payloads: list[dict[str, Any]] = []
    loaded: list[str] = []
    for url in urls:
        if not str(url).startswith("mysql"):
            raise RuntimeError("intent_clusters 只支持 MySQL（禁止 SQLite）")
        engine = create_engine(url, future=True)
        try:
            with engine.connect() as connection:
                rows = connection.execute(
                    text("select payload_json from turn_snapshot")
                ).fetchall()
            for (raw,) in rows:
                if isinstance(raw, dict):
                    payloads.append(raw)
                    continue
                try:
                    parsed = json.loads(raw or "{}")
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(parsed, dict):
                    payloads.append(parsed)
            loaded.append(url)
        except SQLAlchemyError:
            continue
        finally:
            engine.dispose()
    return payloads, loaded


def main() -> int:
    args = parse_args()
    if args.db:
        print("已禁用 SQLite 读取；请改用 --database-url 指定 MySQL 连接串。")
        return 2
    if args.database_url:
        urls = list(args.database_url)
    else:
        from scripts.acceptance_db import runtime_mysql_url

        urls = [runtime_mysql_url()]
    payloads, loaded = _load_payloads(urls)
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
