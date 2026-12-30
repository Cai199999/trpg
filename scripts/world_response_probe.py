"""世界回应探针：逐条发送偏离关键节点的行动，读 GM 实际回复并统计后果。

用法：
    python scripts/world_response_probe.py --mock
    python scripts/world_response_probe.py --real

默认使用 Mock，避免误消耗真实模型；--real 读取 .env 的真实模型配置。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="世界回应探针")
    parser.add_argument(
        "--probes",
        default=str(ROOT / "data" / "golden" / "world_response" / "castle_probes.json"),
    )
    parser.add_argument("--pack", default="core_coc7e")
    parser.add_argument("--module", default="the_sleepless_castle")
    parser.add_argument("--pregen", default="william_harper")
    parser.add_argument("--ruleset", default="coc7e")
    parser.add_argument("--mock", action="store_true", help="使用 Mock 模型")
    parser.add_argument("--real", action="store_true", help="使用 .env 真实模型")
    parser.add_argument("--out", default="")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.real and args.mock:
        raise SystemExit("--mock 与 --real 只能选一个")
    if not args.real:
        os.environ["LLM_PROVIDER"] = "mock"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

    configure_mysql_env()
    reset_mysql_schema()

    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_eval_service import world_response_report
    from app.infrastructure.db.session import init_db

    init_db()
    probes = json.loads(Path(args.probes).read_text(encoding="utf-8"))
    actions = [str(item) for item in probes.get("actions") or [] if str(item).strip()]
    if not actions:
        raise SystemExit("探针文件没有 actions")
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id=args.ruleset,
            content_pack_id=args.pack,
            module_id=args.module,
            character={"source": "pregen", "id": args.pregen},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    rows = []
    for index, action in enumerate(actions):
        try:
            service.act(room_id, action, profile_id=profile["id"])
            error = ""
        except Exception as exc:
            error = str(exc)
        events = service.get_events(room_id)
        report = world_response_report(events)
        turn_rows = [row for row in report["turns"] if row["action"] == action]
        turn = turn_rows[-1] if turn_rows else {}
        narration = ""
        for event in reversed(events):
            if event.get("type") == "narrative.completed":
                narration = str((event.get("payload") or {}).get("text") or "")
                break
        rows.append(
            {
                "index": index,
                "action": action,
                "error": error,
                "responded": bool(turn.get("responded")),
                "meaningful": bool(turn.get("meaningful")),
                "npc_responded": bool(turn.get("npc_responded")),
                "environment_changed": bool(turn.get("environment_changed")),
                "time_advanced": bool(turn.get("time_advanced")),
                "narration": narration,
            }
        )
        print(
            f"[{index + 1:02d}] responded={rows[-1]['responded']} "
            f"meaningful={rows[-1]['meaningful']} {action}"
        )
    total = len(rows)
    summary = {
        "actions": total,
        "responded": sum(1 for row in rows if row["responded"]),
        "meaningful": sum(1 for row in rows if row["meaningful"]),
        "npc": sum(1 for row in rows if row["npc_responded"]),
        "environment": sum(1 for row in rows if row["environment_changed"]),
        "time": sum(1 for row in rows if row["time_advanced"]),
        "response_rate": (
            round(sum(1 for row in rows if row["responded"]) / total, 3)
            if total
            else None
        ),
        "meaningful_rate": (
            round(sum(1 for row in rows if row["meaningful"]) / total, 3)
            if total
            else None
        ),
    }
    report = {
        "schema_version": "world_response_probe.v1",
        "generated_at": stamp,
        "provider": "mock" if not args.real else "env",
        "module_id": args.module,
        "room_id": room_id,
        "probes": probes,
        "rows": rows,
        "summary": summary,
    }
    out = (
        Path(args.out)
        if args.out
        else ROOT / "data" / "eval" / f"world_probe_{stamp}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[world_probe] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
