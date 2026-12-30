#!/usr/bin/env python3
"""14.8C RAG 召回离线分析/调优比较脚本（只读日志与标注集，不改默认配置）。

用法：
    .venv/bin/python scripts/rag_tune.py --analyze --room-id 1 --json-out ...
    .venv/bin/python scripts/rag_tune.py --compare \
        --eval-set data/golden/rag_eval/retrieval_eval_set.json \
        --profiles baseline,narrative_clue_boost,reference_recent_focus \
        --json-out data/golden/eval/rag_tuning_compare.json
    .venv/bin/python scripts/rag_tune.py --compare --logs-file logs.json \
        --eval-set cases.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_EVAL_SET = ROOT / "data" / "golden" / "rag_eval" / "retrieval_eval_set.json"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RAG 召回日志分析/调优比较")
    parser.add_argument("--analyze", action="store_true", help="分析低召回/未注入/未使用")
    parser.add_argument("--compare", action="store_true", help="比较检索 profile")
    parser.add_argument("--room-id", type=int, default=None)
    parser.add_argument("--window-days", type=int, default=30)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--logs-file", default="", help="离线日志 JSON 数组或 {items:[...]}")
    parser.add_argument("--eval-set", default=str(DEFAULT_EVAL_SET))
    parser.add_argument(
        "--profiles",
        default="baseline,narrative_clue_boost,reference_recent_focus",
        help="逗号分隔 profile 名称",
    )
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--json-out", default="")
    return parser.parse_args(argv)


def _load_logs(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.logs_file:
        raw = json.loads(Path(args.logs_file).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            items = raw.get("items") or raw.get("logs") or []
        else:
            items = raw
        return [item for item in items if isinstance(item, dict)]
    from app.application import rag_log_service

    return rag_log_service.list_logs(
        room_id=args.room_id,
        window_days=args.window_days if args.window_days > 0 else None,
        limit=max(1, min(int(args.limit), 500)),
        include_payload=True,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from app.domain.rag_tuning import (
        SCHEMA_VERSION,
        analyze_logs,
        compare_profiles,
    )

    if not args.analyze and not args.compare:
        args.analyze = True
    logs = _load_logs(args)
    output: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "room_id": args.room_id,
        "log_count": len(logs),
    }
    if args.analyze:
        output["analysis"] = analyze_logs(logs, limit=20)
    if args.compare:
        eval_path = Path(args.eval_set)
        if not eval_path.exists():
            print(f"[FAIL] 评测集不存在：{eval_path}")
            return 2
        eval_set = json.loads(eval_path.read_text(encoding="utf-8"))
        names = [item.strip() for item in args.profiles.split(",") if item.strip()]
        output["comparison"] = compare_profiles(
            logs,
            eval_set,
            profiles=names,
            default_top_k=int(args.top_k or 10),
        )
    text = json.dumps(output, ensure_ascii=False, indent=2)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
