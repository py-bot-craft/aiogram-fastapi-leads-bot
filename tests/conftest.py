from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# Локальная папка с зависимостями (если fastapi/openpyxl не стоят в общем venv).
VENDOR = ROOT / ".vendor"
if VENDOR.is_dir() and str(VENDOR) not in sys.path:
    sys.path.append(str(VENDOR))

from src.storage import LeadRepository  # noqa: E402

API_KEY = "test-admin-key-" + "x" * 24


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "leads.db"


@pytest.fixture
def repo(db_path: Path) -> LeadRepository:
    repository = LeadRepository(db_path)
    repository.init_schema()
    return repository


@pytest.fixture
def api_env(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> Path:
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("ADMIN_API_KEY", API_KEY)
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    return db_path


@pytest.fixture
def client(api_env: Path):
    from fastapi.testclient import TestClient

    from src.api import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def auth() -> dict[str, str]:
    return {"X-API-Key": API_KEY}
