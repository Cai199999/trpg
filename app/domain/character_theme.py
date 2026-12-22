"""角色主题色：每个角色随机分配一个主题色，用于头像与界面强调色。"""

from __future__ import annotations

import re
import secrets
from typing import Any, Iterable

THEME_COLOR_PALETTE: tuple[str, ...] = (
    "#e07a5f",
    "#4d8df7",
    "#9a7bff",
    "#e3a53a",
    "#2fb7a8",
    "#d65db1",
    "#7fb347",
    "#ef6f6c",
    "#4fb3e8",
    "#b487f5",
    "#f09b3a",
    "#36b37e",
)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def is_valid_theme_color(value: Any) -> bool:
    return bool(_HEX_COLOR_RE.match(str(value or "").strip()))


def random_theme_color(*, exclude: Iterable[str] | None = None) -> str:
    used = {
        str(item).strip().lower()
        for item in (exclude or ())
        if is_valid_theme_color(item)
    }
    pool = [
        color
        for color in THEME_COLOR_PALETTE
        if color.lower() not in used
    ]
    if pool:
        return secrets.choice(pool)
    # 调色板用尽时继续随机生成未占用的十六进制颜色，保证角色主题色不重复。
    for _ in range(256):
        candidate = f"#{secrets.randbelow(0xFFFFFF):06x}"
        if candidate.lower() not in used:
            return candidate
    return f"#{secrets.randbelow(0xFFFFFF):06x}"


def ensure_theme_color(
    sheet: dict[str, Any],
    *,
    exclude: Iterable[str] | None = None,
    randomize: bool = False,
) -> str:
    """保证角色卡带有合法的 theme_color；已有则保留（除非要求重新随机）。"""
    used = {
        str(item).strip().lower()
        for item in (exclude or ())
        if is_valid_theme_color(item)
    }
    existing = str(sheet.get("theme_color") or "").strip()
    if (
        not randomize
        and is_valid_theme_color(existing)
        and existing.lower() not in used
    ):
        return existing
    color = random_theme_color(exclude=used)
    sheet["theme_color"] = color
    return color


def shade_hex(color: str, factor: float = 0.35) -> str:
    """把十六进制颜色压暗，用于头像背景。"""
    value = str(color or "").strip()
    if not is_valid_theme_color(value):
        value = THEME_COLOR_PALETTE[0]
    rgb = [int(value[index : index + 2], 16) for index in (1, 3, 5)]
    scaled = [max(0, min(255, int(round(channel * factor)))) for channel in rgb]
    return "#" + "".join(f"{channel:02x}" for channel in scaled)
