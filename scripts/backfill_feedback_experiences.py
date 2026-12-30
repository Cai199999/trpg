#!/usr/bin/env python3
"""把历史 Feedback 记录幂等回填为叙事经验候选卡。

用法：
    python scripts/backfill_feedback_experiences.py --dry-run
    python scripts/backfill_feedback_experiences.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import runtime_mysql_url  # noqa: E402

os.environ.setdefault("DATABASE_URL", runtime_mysql_url())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="历史反馈回填为经验候选卡")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    from app.application.feedback_experience_service import (
        backfill_existing_feedback,
    )

    report = backfill_existing_feedback(dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
