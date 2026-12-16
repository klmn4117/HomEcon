from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api import create_app
from backend.models import User


def test_auth_required(client):
    for path in ["/users", "/categories", "/auth/me"]:
        assert client.get(path).status_code == 401
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "username,password",
    [
        ("admin", "wrong"),
        ("unknown", "test-password-123"),
    ],
)
def test_bad_login(client, username, password):
    assert (
        client.post("/auth/login", json={"username": username, "password": password}).status_code
        == 401
    )


def test_no_hash_exposure(client, admin_headers):
    response = client.get("/users", headers=admin_headers)
    assert response.status_code == 200
    assert len(response.json()) == 2
    assert "password_hash" not in response.text
    assert client.get("/auth/me", headers=admin_headers).json()["username"] == "admin"


def test_admin_provisioning_and_duplicate(client, admin_headers):
    body = {"username": "new", "display_name": "家族", "password": "a-long-test-password"}
    response = client.post("/users", json=body, headers=admin_headers)
    assert response.status_code == 201
    assert "password" not in response.json()
    assert client.post("/users", json=body, headers=admin_headers).status_code == 409
    assert (
        client.post(
            "/auth/login", json={"username": "new", "password": body["password"]}
        ).status_code
        == 200
    )


def test_member_cannot_administer(client):
    token = client.post(
        "/auth/login", json={"username": "member", "password": "test-password-123"}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/categories", headers=headers).status_code == 200
    assert client.post("/categories", json={"name": "追加"}, headers=headers).status_code == 403
    assert (
        client.patch("/categories/1", json={"is_active": False}, headers=headers).status_code == 403
    )
    assert (
        client.post(
            "/users",
            json={"username": "new", "display_name": "家族", "password": "a-long-test-password"},
            headers=headers,
        ).status_code
        == 403
    )


def test_categories_preserve_disabled_history(client, admin_headers):
    response = client.get("/categories", headers=admin_headers)
    assert [c["name"] for c in response.json()] == ["食品", "日用品", "衣料品", "嗜好品"]
    assert (
        client.patch(
            "/categories/1", json={"name": "食料品", "is_active": False}, headers=admin_headers
        ).status_code
        == 200
    )
    assert len(client.get("/categories", headers=admin_headers).json()) == 3
    all_categories = client.get("/categories?include_inactive=true", headers=admin_headers).json()
    assert len(all_categories) == 4
    assert all_categories[0]["name"] == "食料品"
    assert client.delete("/categories/1", headers=admin_headers).status_code == 405
    assert (
        client.post("/categories", json={"name": "日用品"}, headers=admin_headers).status_code
        == 409
    )
    assert (
        client.post("/categories", json={"name": "交通費"}, headers=admin_headers).status_code
        == 201
    )


@pytest.mark.parametrize(
    "body", [{"name": "   "}, {"name": None}, {"is_active": None}, {"sort_order": 1.2}]
)
def test_invalid_category(client, admin_headers, body):
    assert client.patch("/categories/1", json=body, headers=admin_headers).status_code == 422


def test_disabled_user_token_rejected(app, client, admin_headers):
    with Session(app.state.engine) as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        user.is_active = False
        db.commit()
    assert client.get("/auth/me", headers=admin_headers).status_code == 401
    assert (
        client.post(
            "/auth/login", json={"username": "admin", "password": "test-password-123"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize("kind", ["expired", "wrong-secret", "missing-exp", "tampered"])
def test_invalid_tokens(app, client, kind):
    payload = {
        "sub": "1",
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(hours=1),
        "iss": "home-economics-manage",
        "aud": "household-api",
    }
    secret = app.state.secret
    if kind == "expired":
        payload["exp"] = datetime.now(UTC) - timedelta(seconds=1)
    elif kind == "missing-exp":
        del payload["exp"]
    elif kind == "wrong-secret":
        secret = "a-different-secret-with-32-bytes-minimum"
    token = jwt.encode(payload, secret, algorithm="HS256")
    if kind == "tampered":
        token = "invalid." + token
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_secret_required(monkeypatch):
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        create_app()
