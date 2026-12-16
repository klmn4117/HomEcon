from fastapi.testclient import TestClient


def test_login_limit_is_shared_across_accounts_and_ignores_forwarded_headers(
    app, tmp_path, monkeypatch
):
    app.state.image_directory = tmp_path / "images"
    clock = 100.0
    monkeypatch.setattr("backend.login_limit.monotonic", lambda: clock)
    credentials = {"username": "admin", "password": "test-password-123"}
    with TestClient(app, client=("192.0.2.10", 12345)) as client:
        for n in range(10):
            response = client.post(
                "/auth/login",
                json={"username": f"attempt-{n}", "password": "wrong"},
                headers={"X-Forwarded-For": f"192.0.2.{20 + n}"},
            )
            assert response.status_code == 401
        response = client.post("/auth/login", json=credentials)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "60"
        other = TestClient(app, client=("192.0.2.11", 12345))
        assert other.post("/auth/login", json=credentials).status_code == 200
        clock += 60
        assert client.post("/auth/login", json=credentials).status_code == 200
