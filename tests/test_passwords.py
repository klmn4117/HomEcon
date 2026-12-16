import pytest

OLD = "test-password-123"
NEW = "new-password-456"


def login(client, username="member", password=OLD):
    response = client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def reset_body(client, headers, **values):
    target = next(user for user in client.get("/users", headers=headers).json() if user["id"] == 2)
    return {
        "admin_password": OLD,
        "new_password": NEW,
        "expected_revision": target["revision"],
        **values,
    }


def test_self_change_revokes_all_sessions_and_preserves_history(client):
    first, second = login(client), login(client)
    assert (
        client.post(
            "/auth/password", headers=first, json={"current_password": OLD, "new_password": NEW}
        ).status_code
        == 204
    )
    for headers in (first, second):
        assert client.get("/auth/me", headers=headers).status_code == 401
    assert (
        client.post("/auth/login", json={"username": "member", "password": OLD}).status_code == 401
    )
    assert client.get("/auth/me", headers=login(client, password=NEW)).json()["id"] == 2


def test_wrong_current_password_does_not_expire_session(client):
    headers = login(client)
    response = client.post(
        "/auth/password",
        headers=headers,
        json={"current_password": "incorrect", "new_password": NEW},
    )
    assert response.status_code == 400
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert login(client)


@pytest.mark.parametrize("new", ["short", "x" * 257, None, 123])
def test_invalid_password_never_changes_credentials(client, new):
    headers = login(client)
    assert (
        client.post(
            "/auth/password", headers=headers, json={"current_password": OLD, "new_password": new}
        ).status_code
        == 422
    )
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert login(client)


def test_password_whitespace_is_preserved_and_no_plaintext_is_returned(client):
    headers = login(client)
    value = "  space-password-123  "
    response = client.post(
        "/auth/password", headers=headers, json={"current_password": OLD, "new_password": value}
    )
    assert response.status_code == 204 and not response.content
    assert login(client, password=value)
    assert (
        client.post(
            "/auth/login", json={"username": "member", "password": value.strip()}
        ).status_code
        == 401
    )
    response = client.post(
        "/auth/password",
        headers=login(client, password=value),
        json={"current_password": value, "new_password": "private"},
    )
    assert response.status_code == 422
    assert "private" not in response.text and value not in response.text


def test_admin_reset_requires_reauthentication_and_only_revokes_target(client, admin_headers):
    member = login(client)
    body = reset_body(client, admin_headers, admin_password="wrong")
    assert client.post("/users/2/password", headers=admin_headers, json=body).status_code == 403
    assert client.get("/auth/me", headers=member).status_code == 200
    body["admin_password"] = OLD
    response = client.post("/users/2/password", headers=admin_headers, json=body)
    assert response.status_code == 204 and not response.content
    assert client.get("/auth/me", headers=member).status_code == 401
    assert client.get("/auth/me", headers=admin_headers).status_code == 200
    assert login(client, password=NEW)


def test_regular_user_cannot_reset_others_or_self(client, admin_headers):
    body = reset_body(client, admin_headers)
    assert client.post("/users/1/password", headers=login(client), json=body).status_code == 403
    assert client.post("/users/1/password", headers=admin_headers, json=body).status_code == 409
    assert (
        client.post(
            "/auth/password", json={"current_password": OLD, "new_password": NEW}
        ).status_code
        == 401
    )


def test_reset_stopped_user_keeps_them_stopped_and_old_sessions_revoked(client, admin_headers):
    member = login(client)
    client.patch("/users/2", json={"is_active": False}, headers=admin_headers)
    assert (
        client.post(
            "/users/2/password", json=reset_body(client, admin_headers), headers=admin_headers
        ).status_code
        == 204
    )
    assert (
        client.post("/auth/login", json={"username": "member", "password": NEW}).status_code == 401
    )
    client.patch("/users/2", json={"is_active": True}, headers=admin_headers)
    assert client.get("/auth/me", headers=member).status_code == 401
    assert login(client, password=NEW)


def test_reset_stale_target_missing_target_and_same_password_are_rejected(client, admin_headers):
    body = reset_body(client, admin_headers)
    client.patch("/users/2", json={"display_name": "Changed"}, headers=admin_headers)
    assert client.post("/users/2/password", headers=admin_headers, json=body).status_code == 409
    assert client.post("/users/999/password", headers=admin_headers, json=body).status_code == 404
    headers = login(client)
    assert (
        client.post(
            "/auth/password", headers=headers, json={"current_password": OLD, "new_password": OLD}
        ).status_code
        == 409
    )
    assert client.get("/auth/me", headers=headers).status_code == 200
