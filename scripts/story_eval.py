"""故事结构评测 CLI。

用法：
    # 检查一局房间
    python scripts/story_eval.py --room-id 104 \
        --database-url mysql+pymysql://user:pass@127.0.0.1:3306/trpg_coc

    # 检查一个内容包模组的节点图
    python scripts/story_eval.py --pack core_coc7e --version 1.0.0 \
        --module-id the_sleepless_castle

    # 检查故事黄金集
    python scripts/story_eval.py --golden data/golden/stories/the_sleepless_castle_room104.json

加 --strict 时，status=fail 会返回退出码 1，可用于 CI。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="故事结构评测")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--room-id", type=int)
    group.add_argument("--golden")
    group.add_argument("--module-id")
    group.add_argument(
        "--all-modules",
        action="store_true",
        help="检查所有内容包的全部模组节点图",
    )
    parser.add_argument("--pack", default="core_coc7e")
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument(
        "--database-url",
        default="",
        help="房间模式使用；默认沿用当前 DATABASE_URL",
    )
    parser.add_argument(
        "--elements",
        default="",
        help="可选：逗号分隔的注入元素，检查后续保留/整合（A2）",
    )
    parser.add_argument("--out", default="", help="报告输出路径；默认打印")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="status=fail 时返回退出码 1",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    report: dict
    elements = [
        item.strip() for item in str(args.elements or "").split(",") if item.strip()
    ]
    if args.all_modules:
        from app.application.story_eval_service import module_graph_report
        from app.infrastructure.content.loader import ContentPackLoader

        items = []
        for pack in ContentPackLoader().load_all():
            for module in pack.modules.values():
                graph = module_graph_report(module.data)
                items.append(
                    {
                        "pack_id": pack.id,
                        "pack_version": pack.version,
                        "module_id": module.id,
                        "title": module.title,
                        "status": graph["status"],
                        "graph": graph,
                    }
                )
        statuses = [item["status"] for item in items]
        report = {
            "schema_version": "story_eval.v1",
            "kind": "module_graph_all",
            "items": items,
            "summary": {
                "modules": len(items),
                "pass": statuses.count("pass"),
                "warn": statuses.count("warn"),
                "fail": statuses.count("fail"),
            },
            "status": (
                "fail"
                if "fail" in statuses
                else "warn" if "warn" in statuses else "pass"
            ),
            "failed_gates": [
                item["module_id"] for item in items if item["status"] == "fail"
            ],
        }
    elif args.golden:
        from app.application.story_eval_service import golden_report

        golden = json.loads(Path(args.golden).read_text(encoding="utf-8"))
        report = golden_report(golden, elements=elements or None)
    elif args.module_id:
        from app.application.story_eval_service import module_graph_report
        from app.infrastructure.content.loader import ContentPackLoader

        pack = ContentPackLoader().get(args.pack, args.version)
        module = pack.module(args.module_id)
        report = {
            "schema_version": "story_eval.v1",
            "kind": "module_graph",
            "module": {
                "id": module.id,
                "title": module.title,
                "pack_id": pack.id,
                "pack_version": pack.version,
            },
            "graph": module_graph_report(module.data),
        }
        report["status"] = report["graph"]["status"]
        report["failed_gates"] = (
            [] if report["status"] != "fail" else report["graph"]["fail_reasons"]
        )
    else:
        from app.application.story_eval_service import room_report

        report = room_report(args.room_id, elements=elements or None)

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"[story_eval] {report['status']} -> {out}")
    else:
        print(text)
    if args.strict and report.get("status") == "fail":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
