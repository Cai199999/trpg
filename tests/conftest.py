import os
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./data/test_trpg.db"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["DICE_SEED"] = "7"
os.environ["AGENT_WORKER_ENABLED"] = "false"

Path("data/test_trpg.db").unlink(missing_ok=True)

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
