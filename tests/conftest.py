import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.api import create_app
from backend.models import User
from backend.security import passwords


@pytest.fixture
def app(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config("alembic.ini"), "head")
    app = create_app(url, "test-secret-that-is-at-least-32-bytes-long")
    with Session(app.state.engine) as db:
        for name, admin in [("admin", True), ("member", False)]:
            db.add(
                User(
                    username=name,
                    display_name=name,
                    is_admin=admin,
                    password_hash=passwords.hash("test-password-123"),
                )
            )
        db.commit()
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def admin_headers(client):
    result = client.post("/auth/login", json={"username": "admin", "password": "test-password-123"})
    assert result.status_code == 200
    return {"Authorization": f"Bearer {result.json()['access_token']}"}
