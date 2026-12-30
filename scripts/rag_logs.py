#!/usr/bin/env python3
"""RAG 检索结构化日志离线回放/统计/清理脚本（14.8A）。

用法：
    .venv/bin/python scripts/rag_logs.py --summary
    .venv/bin/python scripts/rag_logs.py --list --room-id 1 --limit 20
    .venv/bin/python scripts/rag_logs.py --replay-log 12 --expected-seqs 3,5
    .venv/bin/python scripts/rag_logs.py --replay-file data/rag_log_payload.json
    .venv/bin/python scripts/rag_logs.py --evaluate \
        --eval-set data/golden/rag_eval/retrieval_eval_set.json --room-id 1
    .venv/bin/python scripts/rag_logs.py --prune --older-than-days 30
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


def _parse_seqs(raw: str) -> list[int]:
    values: list[int] = []
    for part in str(raw or "").replace(";", ",").split(","):
        text = part.strip()
        if text.lstrip("-").isdigit():
            values.append(int(text))
    return values


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RAG 检索结构化日志工具")
    parser.add_argument("--summary", action="store_true", help="输出趋势统计")
    parser.add_argument("--list", action="store_true", help="列出最近日志")
    parser.add_argument("--room-id", type=int, default=None)
    parser.add_argument("--turn-id", default="")
    parser.add_argument("--phase", default="")
    parser.add_argument("--scope", default="")
    parser.add_argument("--window-days", type=int, default=30)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--include-payload", action="store_true")
    parser.add_argument("--replay-log", type=int, default=0)
    parser.add_argument("--replay-file", default="")
    parser.add_argument("--expected-seqs", default="")
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument(
        "--eval-set", default=str(DEFAULT_EVAL_SET), help="标注检索评测集路径"
    )
    parser.add_argument("--prune", action="store_true")
    parser.add_argument("--older-than-days", type=int, default=None)
    parser.add_argument("--json-out", default="")
    return parser.parse_args(argv)


def _emit(payload: dict[str, Any], json_out: str, fallback_name: str) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    target = Path(json_out) if json_out else ROOT / "data" / "eval" / fallback_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text + "\n", encoding="utf-8")
    print(text)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from app.application import rag_log_service

    if args.prune:
        deleted = rag_log_service.prune(older_than_days=args.older_than_days)
        payload = {
            "schema_version": "rag_log_prune.v1",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "older_than_days": args.older_than_days,
            "deleted": deleted,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.replay_file:
        raw = json.loads(Path(args.replay_file).read_text(encoding="utf-8"))
        payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else raw
        replay = rag_log_service.replay_payload(
            payload,
            expected_seqs=_parse_seqs(args.expected_seqs),
            top_k=args.top_k,
            log_id=raw.get("id") if isinstance(raw, dict) else None,
        )
        _emit(
            replay,
            args.json_out,
            f"rag_replay_{Path(args.replay_file).stem}.json",
        )
        return 0

    if args.replay_log:
        replay = rag_log_service.replay_log(
            args.replay_log,
            expected_seqs=_parse_seqs(args.expected_seqs),
            top_k=args.top_k,
        )
        _emit(replay, args.json_out, f"rag_replay_log_{args.replay_log}.json")
        return 0

    if args.evaluate:
        eval_path = Path(args.eval_set)
        if not eval_path.exists():
            print(f"[FAIL] 评测集不存在：{eval_path}")
            return 2
        eval_set = json.loads(eval_path.read_text(encoding="utf-8"))
        logs = rag_log_service.list_logs(
            room_id=args.room_id,
            window_days=args.window_days if args.window_days > 0 else None,
            limit=max(1, min(int(args.limit), 500)),
            include_payload=True,
        )
        result = rag_log_service.evaluate_eval_set(
            eval_set, logs, room_id=args.room_id
        )
        result["eval_set"] = str(eval_path)
        _emit(result, args.json_out, "rag_eval_latest.json")
        return 0

    window = args.window_days if args.window_days > 0 else None
    payload: dict[str, Any] = {
        "schema_version": rag_log_service.SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "summary": rag_log_service.summary(
            window_days=window, room_id=args.room_id
        ),
    }
    if args.list or not args.summary:
        payload["items"] = rag_log_service.list_logs(
            room_id=args.room_id,
            turn_id=args.turn_id,
            phase=args.phase,
            scope=args.scope,
            window_days=window,
            limit=args.limit,
            offset=args.offset,
            include_payload=args.include_payload,
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
