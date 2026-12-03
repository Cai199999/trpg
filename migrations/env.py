"""Alembic 运行环境：数据库地址统一从应用配置读取。

注意：
- 不使用 autogenerate 的 target_metadata，迁移脚本全部显式编写；
- SQLite 使用 batch 模式，避免 ALTER TABLE 限制；
- 相对 SQLite 路径在 app.config.resolve_database_url() 中转为绝对路径，
  避免从不同工作目录启动时连到错误的库。
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import resolve_database_url

config = context.config
# 允许调用方（测试/脚本）显式指定 URL；否则从应用配置解析。
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", resolve_database_url())

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None
DATABASE_URL = config.get_main_option("sqlalchemy.url")
IS_SQLITE = DATABASE_URL.startswith("sqlite")


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连接数据库。"""
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=IS_SQLITE,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连接数据库并执行迁移。"""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=IS_SQLITE,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
