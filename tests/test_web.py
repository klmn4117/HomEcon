from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.web import mount_ui


def test_built_ui_is_served_without_shadowing_api_or_images(tmp_path):
    (tmp_path / "index.html").write_text('<html lang="ja">家計簿</html>', encoding="utf-8")
    app = FastAPI()
    mount_ui(app, tmp_path)
    with TestClient(app) as client:
        assert client.get("/").url.path == "/ui/"
        assert "家計簿" in client.get("/ui/").text
        assert client.get("/ui/missing.js").status_code == 404
        assert client.get("/ui/../pyproject.toml").status_code == 404
        assert client.get("/receipts/1/image").status_code == 404


def test_api_remains_usable_without_frontend_build(tmp_path):
    app = FastAPI()
    mount_ui(app, tmp_path)
    with TestClient(app) as client:
        assert client.get("/ui/").status_code == 404
