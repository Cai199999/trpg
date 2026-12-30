"""Alembic 运行环境：数据库地址统一从应用配置读取。

注意：
- 不使用 autogenerate 的 target_metadata，迁移脚本全部显式编写；
- 运行时只支持 MySQL，禁止 SQLite；
- 数据库地址统一从应用配置读取，测试/脚本可通过 Config 显式指定。
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from app.config import resolve_database_url

config = context.config
# 允许调用方（测试/脚本）显式指定 URL；否则从应用配置解析。
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", resolve_database_url())

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None
DATABASE_URL = config.get_main_option("sqlalchemy.url")
if DATABASE_URL.startswith("sqlite"):
    raise RuntimeError("数据库迁移禁止使用 SQLite；请配置 MySQL 连接串")


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连接数据库。"""
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=False,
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
        if connection.dialect.name == "mysql":
            # MySQL 默认 alembic_version 为 VARCHAR(32)，装不下长 revision id；
            # 在迁移前确保存在 VARCHAR(255) 版本表，Alembic 会直接复用。
            connection.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version ("
                    "version_num VARCHAR(255) NOT NULL, "
                    "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
                    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
                )
            )
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=False,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
