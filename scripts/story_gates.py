"""故事硬门槛检查 CLI（CI / 发布前 / 调试）。

用法：
    # 检查房间蓝图 + 回合快照硬门槛
    .venv/bin/python scripts/story_gates.py --room-id 1 \
        --database-url mysql+pymysql://user:pass@127.0.0.1:3306/trpg_test

    # 单独检查一份蓝图/含 blueprint 的 run_sheet JSON
    .venv/bin/python scripts/story_gates.py --blueprint data/golden/stories/blueprint.json

加 --strict 时，任一硬门槛失败返回退出码 1，可用于 CI。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="故事硬门槛检查")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--room-id", type=int)
    group.add_argument("--blueprint")
    parser.add_argument("--database-url", default="")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--out", default="")
    parser.add_argument("--strict", action="store_true")
    return parser.parse_args()


def _load_blueprint_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(payload.get("blueprint"), dict):
        return payload["blueprint"], payload
    blueprint = payload.get("blueprint") if isinstance(payload.get("blueprint"), dict) else payload
    projected_theme = (
        (blueprint.get("stages") or {}).get("theme", {}).get("content", {})
        if isinstance(blueprint, dict)
        else {}
    )
    # 只有 blueprint 文件时，用投影结果做漂移对照基准，避免误报。
    from app.domain.story_blueprint import project_blueprint_to_run_sheet

    return blueprint, project_blueprint_to_run_sheet(blueprint)


def build_blueprint_gate_report(path: str) -> dict[str, Any]:
    from app.application.story_gate_service import blueprint_gates

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    blueprint, run_sheet = _load_blueprint_payload(payload)
    return blueprint_gates(blueprint, run_sheet)


def build_room_gate_report(room_id: int, *, limit: int = 200) -> dict[str, Any]:
    from app.application.debug_snapshot import DebugSnapshotService
    from app.application.story_gate_service import aggregate_gates
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    repo = GameRepository()
    with db_session() as session:
        room = repo.get_room(session, room_id)
        if room is None:
            raise SystemExit(f"[FAIL] 房间不存在：{room_id}")
        run_sheet = dict(room.run_sheet_json or {})
        snapshots = DebugSnapshotService().list(
            session, room_id, limit=max(1, min(int(limit), 500))
        )
    return aggregate_gates(
        blueprint=run_sheet.get("blueprint"),
        run_sheet=run_sheet,
        snapshots=snapshots,
    )


def main() -> int:
    args = parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    if args.room_id:
        report = build_room_gate_report(args.room_id, limit=args.limit)
    else:
        report = build_blueprint_gate_report(args.blueprint)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"[story_gates] {report.get('status')} -> {out}")
    else:
        print(text)
    if args.strict and report.get("status") == "fail":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
