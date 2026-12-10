"""跨 SQLite / MySQL 的迁移默认值。

SQLite 接受 `DEFAULT '[]'` / `DEFAULT ''`；
MySQL 8.0.13+ 的 JSON/TEXT 默认值必须是表达式，例如
`DEFAULT (JSON_ARRAY())`、`DEFAULT ('')`。迁移里统一通过本模块生成，
避免为了换库重写历史迁移。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa


def _dialect_name(bind: Any) -> str:
    dialect = getattr(bind, "dialect", bind)
    return str(getattr(dialect, "name", "") or "")


def json_default(bind: Any, value: str = "[]") -> Any:
    """JSON 列的 server_default。"""
    if _dialect_name(bind) != "mysql":
        return value
    text = str(value).strip()
    if text == "[]":
        return sa.text("(JSON_ARRAY())")
    if text == "{}":
        return sa.text("(JSON_OBJECT())")
    return sa.text(f"({value!r})")


def text_default(bind: Any, value: str = "") -> Any:
    """TEXT 列的 server_default。"""
    if _dialect_name(bind) != "mysql":
        return value
    return sa.text(f"({value!r})")
