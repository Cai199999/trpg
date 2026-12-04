"""把一局 AI GM 的风格指标与真实 CoC 黄金数据集并列展示。

用法：
    python scripts/compare_coc_style.py --room-id 42
    python scripts/compare_coc_style.py --room-id 42 --stats-dir data/golden/coc/stats
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.application.game_service import GameService
from app.application.style_metrics import metrics_from_events


def load_reference(stats_dir: Path) -> list[tuple[str, dict]]:
    items = []
    for path in sorted(stats_dir.glob("*.json")):
        stats = json.loads(path.read_text(encoding="utf-8"))
        items.append((path.stem, stats))
    return items


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--room-id", type=int, required=True)
    parser.add_argument("--stats-dir", default="data/golden/coc/stats", type=Path)
    args = parser.parse_args()

    service = GameService()
    view = service.get_session(args.room_id)
    events = service.get_events(args.room_id)
    metrics = metrics_from_events(events, view.target_min)
    references = load_reference(args.stats_dir)

    print(f"# room {args.room_id}: {view.title}")
    print("| 指标 | AI 本局 | " + " | ".join(name for name, _ in references) + " |")
    print("| --- | --- | " + " | ".join("---" for _ in references) + " |")
    rows = [
        ("duration_min", "时长"),
        ("checks_per_10min", "检定/10min"),
        ("player_ratio", "玩家行动占比"),
        ("gm_ratio", "GM 叙事占比"),
        ("hook_rate", "悬念钩子率"),
        ("avg_narration_chars", "平均叙事长度"),
    ]
    for key, label in rows:
        cells = []
        for _, stats in references:
            cells.append(str(stats.get(key, "-")))
        print(f"| {label} | {metrics.get(key, '-')} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
