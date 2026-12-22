#!/usr/bin/env python3
"""修复已有房间/角色库中重复或缺失的角色主题色。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.domain.character_readiness import is_pending_character_sheet  # noqa: E402
from app.domain.character_theme import ensure_theme_color, is_valid_theme_color  # noqa: E402
from app.infrastructure.db.models import Character, RoomCharacter  # noqa: E402
from app.infrastructure.db.session import db_session  # noqa: E402


def main() -> int:
    changed = 0
    with db_session() as session:
        rows = list(
            session.scalars(select(RoomCharacter).order_by(RoomCharacter.room_id, RoomCharacter.id)).all()
        )
        used_by_room: dict[int, set[str]] = {}
        for row in rows:
            sheet = dict(row.state_json or row.snapshot_json or {})
            if is_pending_character_sheet(sheet):
                continue
            used = used_by_room.setdefault(int(row.room_id), set())
            before = str(sheet.get("theme_color") or "").strip().lower()
            color = ensure_theme_color(sheet, exclude=used)
            if color.lower() != before:
                changed += 1
            if str(row.state_json.get("theme_color") or "") != color:
                row.state_json = {**(row.state_json or {}), "theme_color": color}
                row.snapshot_json = {**(row.snapshot_json or {}), "theme_color": color}
            used.add(color.lower())
        characters = list(session.scalars(select(Character).order_by(Character.profile_id, Character.id)).all())
        used_by_profile: dict[int, set[str]] = {}
        for character in characters:
            if character.status == "deleted":
                continue
            sheet = dict(character.sheet_json or {})
            if not sheet:
                continue
            used = used_by_profile.setdefault(int(character.profile_id), set())
            before = str(sheet.get("theme_color") or "").strip().lower()
            color = ensure_theme_color(sheet, exclude=used)
            if color.lower() != before:
                changed += 1
            if str((character.sheet_json or {}).get("theme_color") or "") != color:
                character.sheet_json = {**sheet, "theme_color": color}
            used.add(color.lower())
    print(f"[theme-color] normalized {changed} characters")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
