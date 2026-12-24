import os
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./data/test_trpg.db"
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
# 测试默认按旧前端入口断言；真实启动环境可通过 .env/FRONTEND_MODE=react 切换。
os.environ["FRONTEND_MODE"] = "legacy"

Path("data/test_trpg.db").unlink(missing_ok=True)

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
