import os
from pathlib import Path


def _read_env_file_value(name: str) -> str:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


# 测试标准禁止回退 SQLite：必须使用专用 MySQL 测试库（默认读取 MYSQL_TEST_URL）。
_mysql_test_url = (
    os.environ.get("MYSQL_TEST_URL") or _read_env_file_value("MYSQL_TEST_URL")
)
if not _mysql_test_url.startswith("mysql"):
    raise RuntimeError(
        "测试必须配置 MYSQL_TEST_URL 指向 MySQL 测试库（不允许使用 SQLite）"
    )
os.environ["MYSQL_TEST_URL"] = _mysql_test_url
os.environ["DATABASE_URL"] = _mysql_test_url
# 测试默认跑单进程全模式；独立部署用例用 monkeypatch 临时设置。
os.environ.pop("APP_MODE", None)
os.environ.pop("MODE_DATABASE_URL", None)
os.environ["LLM_PROVIDER"] = "mock"
# 测试默认关闭外部 embedding 网络调用，避免依赖线上服务；相关用例单独 monkeypatch 开启。
os.environ["RETRIEVAL_VECTOR_ENABLED"] = "false"
os.environ["DICE_SEED"] = "7"
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["AI_AUTOPLAY_ENABLED"] = "false"
os.environ["TURN_TIMEOUT_ENABLED"] = "false"
os.environ["WORLD_CLOCK_ENABLED"] = "false"
os.environ["NARRATIVE_QUALITY_WORKER_ENABLED"] = "false"
os.environ["NARRATIVE_REGRESSION_WORKER_ENABLED"] = "false"
# 测试默认关闭异步标题 Agent，避免后台线程与共享 SQLite 产生序号竞争；相关用例显式开启。
os.environ["TITLE_AGENT_LLM_ENABLED"] = "false"
# 测试默认按旧前端入口断言；真实启动环境可通过 .env/FRONTEND_MODE=react 切换。
os.environ["FRONTEND_MODE"] = "legacy"

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session", autouse=True)
def _reset_mysql_test_schema():
    """会话开始时重建 MySQL 测试库结构，避免历史数据累积影响结果。"""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import MetaData, Table, create_engine

    from app.config import settings
    from app.infrastructure.db.models import Base
    from app.infrastructure.db.session import engine as app_engine, init_db

    reset_engine = create_engine(settings.mysql_test_url, future=True)
    Base.metadata.drop_all(reset_engine)
    Table("alembic_version", MetaData()).drop(reset_engine, checkfirst=True)
    reset_engine.dispose()
    app_engine.dispose()
    init_db()
    app_engine.dispose()
    yield


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_mysql_tables(_reset_mysql_test_schema):
    """每个用例前清空 MySQL 测试库业务表；保留迁移种子表（规则目录）。"""
    from app.infrastructure.db.models import Base
    from app.infrastructure.db.session import engine

    preserved_tables = {"ruleset", "ruleset_version"}
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in preserved_tables:
                continue
            connection.execute(table.delete())
