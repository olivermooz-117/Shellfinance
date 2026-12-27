import pytest

from app.config import Config


@pytest.fixture(autouse=True)
def ignore_local_services(monkeypatch):
    monkeypatch.setattr(Config, "REDIS_URL", None)
    monkeypatch.setattr(Config, "GOOGLE_CLIENT_ID", None)
