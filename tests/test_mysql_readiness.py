from sqlalchemy import Column, JSON, MetaData, Table, Text
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.schema import CreateTable

from app.config import resolve_database_url, settings
from migrations.defaults import json_default, text_default


def _ddl(dialect, column) -> str:
    table = Table("sample", MetaData(), column)
    return str(CreateTable(table).compile(dialect=dialect))


def test_mysql_json_and_text_defaults_are_expression_defaults() -> None:
    dialect = mysql.dialect()
    json_ddl = _ddl(
        dialect, Column("payload", JSON, server_default=json_default(dialect, "[]"))
    )
    text_ddl = _ddl(dialect, Column("note", Text, server_default=text_default(dialect)))
    assert "DEFAULT (JSON_ARRAY())" in json_ddl
    assert "DEFAULT ('')" in text_ddl


def test_sqlite_defaults_remain_literal() -> None:
    dialect = sqlite.dialect()
    json_ddl = _ddl(
        dialect, Column("payload", JSON, server_default=json_default(dialect, "[]"))
    )
    text_ddl = _ddl(dialect, Column("note", Text, server_default=text_default(dialect)))
    assert "DEFAULT '[]'" in json_ddl
    assert "DEFAULT ''" in text_ddl


def test_mysql_url_is_passed_through(monkeypatch) -> None:
    url = "mysql+pymysql://user:pass@127.0.0.1:3306/trpg?charset=utf8mb4"
    monkeypatch.setattr(settings, "app_mode", "")
    monkeypatch.setattr(settings, "database_url", url)
    assert resolve_database_url() == url
