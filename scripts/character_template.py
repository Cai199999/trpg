"""角色职业模板工具：列出、匹配、写入并保留模板。

用法：
    .venv/bin/python scripts/character_template.py list
    .venv/bin/python scripts/character_template.py match "我想成为潜水员"
    .venv/bin/python scripts/character_template.py save \
        --key diver --label 潜水员 \
        --aliases 潜水员,潜水 \
        --belief "水下没有秘密，只有还没被看见的东西。" \
        --secret-line "我隐瞒了一次没有上报的沉船事故。"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.character_template_service import (  # noqa: E402
    CharacterTemplateService,
)
from app.infrastructure.db.session import init_db  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="角色职业模板")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    match = sub.add_parser("match")
    match.add_argument("text")
    save = sub.add_parser("save")
    save.add_argument("--key", required=True)
    save.add_argument("--label", required=True)
    save.add_argument("--aliases", default="")
    save.add_argument("--belief", default="")
    save.add_argument("--secret-line", default="")
    save.add_argument("--description", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    init_db()
    service = CharacterTemplateService()
    if args.command == "list":
        print(json.dumps(service.list_templates(), ensure_ascii=False, indent=2))
        return
    if args.command == "match":
        print(json.dumps(service.match(args.text), ensure_ascii=False, indent=2))
        return
    aliases = [item.strip() for item in args.aliases.split(",") if item.strip()]
    saved = service.save_template(
        key=args.key,
        label=args.label,
        aliases=aliases,
        belief=args.belief,
        secret_line=args.secret_line,
        description=args.description,
        source="custom",
    )
    print(json.dumps(saved, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
