"""MySQL 迁移默认值。

MySQL 8.0.13+ 的 JSON/TEXT 默认值必须是表达式，例如
`DEFAULT (JSON_ARRAY())`、`DEFAULT ('')`。迁移里统一通过本模块生成；
非 MySQL 方言直接拒绝，禁止项目回退 SQLite。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa


def _dialect_name(bind: Any) -> str:
    dialect = getattr(bind, "dialect", bind)
    return str(getattr(dialect, "name", "") or "")


def _require_mysql(bind: Any) -> None:
    if _dialect_name(bind) != "mysql":
        raise RuntimeError("数据库迁移只支持 MySQL（禁止使用 SQLite）")


def json_default(bind: Any, value: str = "[]") -> Any:
    """JSON 列的 server_default。"""
    _require_mysql(bind)
    text = str(value).strip()
    if text == "[]":
        return sa.text("(JSON_ARRAY())")
    if text == "{}":
        return sa.text("(JSON_OBJECT())")
    return sa.text(f"({value!r})")


def text_default(bind: Any, value: str = "") -> Any:
    """TEXT 列的 server_default。"""
    _require_mysql(bind)
    return sa.text(f"({value!r})")
