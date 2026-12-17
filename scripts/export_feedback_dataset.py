#!/usr/bin/env python3
"""导出反馈与房间摘要数据资产（只读数据库，JSONL）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="导出反馈与房间摘要数据资产")
    parser.add_argument(
        "--out-dir",
        default="data/golden/dataset/p3_feedback_20261217",
        help="输出目录（默认写入 data/golden/dataset/）",
    )
    parser.add_argument("--room-id", type=int, default=None, help="只导出指定房间")
    parser.add_argument(
        "--all-rooms",
        action="store_true",
        help="导出全部房间摘要（默认仅导出有反馈的房间）",
    )
    args = parser.parse_args()

    from app.application.dataset_export_service import DatasetExportService
    from app.infrastructure.db.session import db_session, init_db

    init_db()
    with db_session() as session:
        summary = DatasetExportService().export(
            session,
            out_dir=args.out_dir,
            room_id=args.room_id,
            all_rooms=bool(args.all_rooms),
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
