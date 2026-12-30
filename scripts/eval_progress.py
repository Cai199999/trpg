"""对局推进评测：从评测库读取回合快照，汇总“有没有推进、卡在哪”。

用法：
    python scripts/eval_progress.py --database-url mysql+pymysql://user:pass@host/trpg_test
    python scripts/eval_progress.py --ruleset coc7e --json

口径：
- 结构性推进：进度状态为 node / ending；
- 有收获回合：clue / npc / check / cost（检定失败也是有效代价）；
- 空转：flavor；
- fallback / repeat 单独统计，不混进空转。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.diagnosis_service import (  # noqa: E402
    diagnose_snapshots,
)

_PROGRESS_ORDER = (
    "ending",
    "node",
    "clue",
    "npc",
    "check",
    "cost",
    "flavor",
    "fallback",
    "repeat",
)


def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def load_rooms(database_url: str, *, ruleset: str = "") -> list[dict[str, Any]]:
    """读取一个 MySQL 评测库里的房间、状态与回合快照。"""
    from sqlalchemy import create_engine, text

    if not str(database_url).startswith("mysql"):
        raise RuntimeError("eval_progress 只支持 MySQL（禁止 SQLite）")
    engine = create_engine(database_url, future=True)
    try:
        with engine.connect() as conn:
            query = text(
                "select id, title, ruleset_id, status, dm_mode, state_json "
                "from room order by id"
            )
            rooms: list[dict[str, Any]] = []
            for room_id, title, ruleset_id, status, dm_mode, state_raw in conn.execute(
                query
            ):
                if ruleset and ruleset_id != ruleset:
                    continue
                payloads: list[dict[str, Any]] = []
                snapshot_rows = conn.execute(
                    text(
                        "select turn_id, mode, payload_json from turn_snapshot "
                        "where room_id=:room_id order by id"
                    ),
                    {"room_id": room_id},
                )
                for turn_id, snapshot_mode, payload_raw in snapshot_rows:
                    payload = _json_dict(payload_raw)
                    payload["turn_id"] = payload.get("turn_id") or turn_id
                    payload["mode"] = payload.get("mode") or snapshot_mode
                    payloads.append({"payload": payload})
                rooms.append(
                    {
                        "room_id": room_id,
                        "title": title,
                        "ruleset_id": ruleset_id,
                        "status": status,
                        "mode": "host_gm" if dm_mode else "ai_gm",
                        "state": _json_dict(state_raw),
                        "payloads": payloads,
                    }
                )
            return rooms
    finally:
        engine.dispose()


def _rate(value: int, total: int) -> float:
    return round(value / total, 3) if total else 0.0


def summarize_room(room: dict[str, Any]) -> dict[str, Any]:
    """把单房间快照压成推进指标。"""
    diag = diagnose_snapshots(
        room["payloads"],
        room_id=room["room_id"],
        ruleset_mode=room["ruleset_id"],
    )
    metrics = diag["metrics"]
    actions = int(metrics["action_turns"])
    progress = dict(metrics["turn_progress"])
    node_turns = progress.get("node", 0) + progress.get("ending", 0)
    gain_turns = (
        progress.get("clue", 0)
        + progress.get("npc", 0)
        + progress.get("check", 0)
        + progress.get("cost", 0)
    )
    stalled = progress.get("flavor", 0)
    fallback = progress.get("fallback", 0) or metrics["fallback_turns"]
    repeated = progress.get("repeat", 0) or metrics["repeated_turns"]
    state = room.get("state") or {}
    ended = room.get("status") == "ended" or bool(state.get("ending_id"))
    action_payloads = [
        item["payload"]
        for item in room["payloads"]
        if item["payload"].get("entry_kind") == "action"
    ]
    rag_after_first_misses: list[dict[str, Any]] = []
    for index, payload in enumerate(action_payloads[1:], start=2):
        raw_hits = payload.get("rag_hit_count")
        if raw_hits is None:
            raw_hits = len(payload.get("rag_recalled_items") or []) + int(
                payload.get("rag_deduped") or 0
            )
        if int(raw_hits) <= 0:
            rag_after_first_misses.append(
                {"index": index, "input": payload.get("player_input") or ""}
            )
    return {
        "room_id": room["room_id"],
        "title": room["title"],
        "ruleset_id": room["ruleset_id"],
        "mode": room["mode"],
        "status": room.get("status"),
        "completed": ended,
        "ending": state.get("ending") or "",
        "turns": metrics["turns"],
        "actions": actions,
        "progress": {
            key: progress.get(key, 0) for key in _PROGRESS_ORDER if progress.get(key)
        },
        "node_advance_rate": _rate(node_turns, actions),
        "gain_rate": _rate(gain_turns, actions),
        "stalled_rate": _rate(stalled, actions),
        "fallback_rate": _rate(fallback, actions),
        "repeat_rate": _rate(repeated, actions),
        "no_resolution": metrics["no_resolution_breakdown"],
        "llm_resolution": metrics["llm_resolution"],
        "auto_resolution": metrics["auto_resolution"],
        "max_guide_attempt": metrics["max_guide_attempt"],
        "replan_count": metrics["replan_count"],
        "replan_modes": metrics["replan_modes"],
        "recovery_nodes": metrics["recovery_nodes_created"],
        "keeper": metrics["coc_keeper"],
        "npc": metrics["coc_npc"],
        "rag_empty_turns": metrics["rag_empty_turns"],
        "rag_hit_turns": metrics["rag_hit_turns"],
        "rag_covered_turns": metrics["rag_covered_turns"],
        "rag_fallback_turns": metrics["rag_fallback_turns"],
        "rag_after_first_misses": rag_after_first_misses,
        "tokens": metrics["llm"]["total_tokens"],
        "diagnosis_status": diag["status"],
        "findings": [
            {"code": item["code"], "severity": item["severity"]}
            for item in diag["findings"]
        ],
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """跨房间汇总；比率按行动回合加权。"""
    progress: Counter[str] = Counter()
    actions = sum(row["actions"] for row in rows)
    for row in rows:
        progress.update(row["progress"])
    node_turns = progress.get("node", 0) + progress.get("ending", 0)
    gain_turns = (
        progress.get("clue", 0)
        + progress.get("npc", 0)
        + progress.get("check", 0)
        + progress.get("cost", 0)
    )
    return {
        "rooms": len(rows),
        "completed": sum(1 for row in rows if row["completed"]),
        "completion_rate": _rate(sum(1 for row in rows if row["completed"]), len(rows)),
        "actions": actions,
        "progress": dict(progress),
        "node_advance_rate": _rate(node_turns, actions),
        "gain_rate": _rate(gain_turns, actions),
        "stalled_rate": _rate(progress.get("flavor", 0), actions),
        "fallback_rate": _rate(progress.get("fallback", 0), actions),
        "repeat_rate": _rate(progress.get("repeat", 0), actions),
        "rag_empty_turns": sum(row["rag_empty_turns"] for row in rows),
        "rag_hit_turns": sum(row["rag_hit_turns"] for row in rows),
        "rag_fallback_turns": sum(row["rag_fallback_turns"] for row in rows),
        "rag_after_first_misses": sum(
            len(row["rag_after_first_misses"]) for row in rows
        ),
        "tokens": sum(row["tokens"] for row in rows),
        "replan_count": sum(row["replan_count"] for row in rows),
        "auto_resolution": sum(row["auto_resolution"] for row in rows),
        "diagnosis_attention": sum(
            1 for row in rows if row["diagnosis_status"] != "ok"
        ),
    }


def render_markdown(rows: list[dict[str, Any]], summary: dict[str, Any]) -> str:
    lines = [
        "# 对局推进评测",
        "",
        "| room | mode | 完局 | 行动 | node/ending | clue/npc/check/cost | stalled | fallback | repeat | RAG命中/首后漏 | guide | replan | tokens | 诊断 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        p = row["progress"]
        lines.append(
            f"| {row['room_id']} | {row['mode']} | "
            f"{'✅' if row['completed'] else '❌'} | {row['actions']} | "
            f"{p.get('node', 0)}/{p.get('ending', 0)} | "
            f"{p.get('clue', 0)}/{p.get('npc', 0)}/"
            f"{p.get('check', 0)}/{p.get('cost', 0)} | "
            f"{p.get('flavor', 0)} | {p.get('fallback', 0)} | "
            f"{p.get('repeat', 0)} | "
            f"{row['rag_hit_turns']}/{len(row['rag_after_first_misses'])} | "
            f"{row['max_guide_attempt']} | "
            f"{row['replan_count']} | {row['tokens']} | "
            f"{row['diagnosis_status']} |"
        )
    lines += [
        "",
        "## 汇总",
        "",
        f"- 房间：{summary['rooms']}，完局：{summary['completed']}"
        f"（{summary['completion_rate']:.0%}）",
        f"- 行动回合：{summary['actions']}",
        f"- 节点/结局推进率：{summary['node_advance_rate']:.0%}",
        f"- 有收获回合率：{summary['gain_rate']:.0%}",
        f"- 空转率：{summary['stalled_rate']:.0%}",
        f"- fallback / repeat：{summary['fallback_rate']:.0%} / "
        f"{summary['repeat_rate']:.0%}",
        f"- RAG 命中行动：{summary['rag_hit_turns']}；"
        f"单字兜底：{summary['rag_fallback_turns']}；"
        f"首个行动之后仍无命中：{summary['rag_after_first_misses']}",
        f"- 总 token：{summary['tokens']}",
        f"- 重规划 / 自动结算：{summary['replan_count']} / "
        f"{summary['auto_resolution']}",
        f"- 诊断为 attention 的房间：{summary['diagnosis_attention']}",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="CoC/TRPG 对局推进评测")
    parser.add_argument(
        "--database-url",
        action="append",
        default=[],
        help="MySQL 评测库连接串，可重复；默认取 DATABASE_URL",
    )
    parser.add_argument("--db", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--ruleset", default="", help="只统计指定规则集，如 coc7e")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--assert-rag-after-first",
        action="store_true",
        help="首个行动之后只要有一次 RAG 零命中就退出 1（用于脚本场景回归）",
    )
    args = parser.parse_args()

    if args.db:
        print("已禁用 SQLite/本地库文件读取；请改用 --database-url 指定 MySQL 连接串。")
        return 2
    if args.database_url:
        urls = list(args.database_url)
    else:
        from scripts.acceptance_db import runtime_mysql_url

        urls = [runtime_mysql_url()]
    rows: list[dict[str, Any]] = []
    for database_url in urls:
        if not str(database_url).startswith("mysql"):
            print("只支持 MySQL 连接串（禁止 SQLite）。")
            return 2
        rows.extend(
            summarize_room(room)
            for room in load_rooms(database_url, ruleset=args.ruleset)
        )
    if not rows:
        print("没有匹配的房间。")
        return 2
    summary = aggregate(rows)
    if args.json:
        print(
            json.dumps(
                {"rooms": rows, "summary": summary}, ensure_ascii=False, indent=2
            )
        )
    else:
        print(render_markdown(rows, summary))
    if args.assert_rag_after_first and summary["rag_after_first_misses"]:
        print(
            "\nRAG 断言失败：首个行动之后仍有 "
            f"{summary['rag_after_first_misses']} 个回合零命中。"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
