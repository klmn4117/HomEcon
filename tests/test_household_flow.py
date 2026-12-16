from datetime import date

from fastapi.testclient import TestClient
from test_receipts import image_bytes

from backend.api import create_app
from backend.backups import create_backup, restore_backup
from backend.ocr import ReceiptData
from backend.receipt_schemas import ItemInput


class ScenarioOCR:
    name = "scenario"
    fails = True

    async def extract(self, image):
        if self.fails:
            raise RuntimeError("simulated OCR failure")
        return ReceiptData(
            store="テスト商店",
            date=date(2026, 11, 10),
            total_jpy=250,
            items=[
                ItemInput(name="牛乳", amount_jpy=300),
                ItemInput(name="値引", amount_jpy=-50, kind="adjustment"),
            ],
        )


def checked(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def sign_in(client, username):
    token = checked(
        client.post("/auth/login", json={"username": username, "password": "test-password-123"})
    )["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_household_flow_across_restart_month_change_and_restore(app, tmp_path, monkeypatch):
    images = tmp_path / "images"
    app.state.image_directory = images
    ocr = ScenarioOCR()
    app.state.ocr_provider = ocr
    month = "2026-10"
    monkeypatch.setattr("backend.wallets.current_month", lambda: month)
    image = image_bytes()

    with TestClient(app) as client:
        admin = sign_in(client, "admin")
        checked(client.patch("/settings/wallet", headers=admin, json={"mode": "multiple"}))
        receipt = checked(
            client.post(
                "/receipts", headers=admin, files={"image": ("receipt.png", image, "image/png")}
            ),
            201,
        )
        path = f"/receipts/{receipt['id']}"
        assert checked(client.get(path, headers=admin))["ocr_status"] == "failed"
        assert client.get(f"{path}/image", headers=admin).content == image

    month = "2026-11"
    ocr.fails = False
    report_path = "/reports/monthly?month=2026-11"
    settlement_path = "/settlements/monthly?month=2026-11"
    restarted = create_app(
        str(app.state.engine.url), app.state.secret, image_directory=images, ocr_provider=ocr
    )
    with TestClient(restarted) as client:
        member = sign_in(client, "member")
        checked(client.post(f"{path}/ocr/retry", headers=member), 202)
        receipt = checked(client.get(path, headers=member))
        assert receipt["ocr_status"] == "review"
        assert receipt["wallet_mode"] == "multiple"
        assert checked(client.get(report_path, headers=member))["total_jpy"] == 0

        corrected = {
            "items": [
                {"name": "牛乳", "amount_jpy": 300, "category_id": 1},
                {"name": "値引", "amount_jpy": -50, "kind": "adjustment"},
            ]
        }
        assert (
            client.post(f"{path}/confirm", json={"payer_user_id": 2}, headers=member).status_code
            == 422
        )
        checked(client.patch(path, json=corrected, headers=member))
        checked(client.post(f"{path}/confirm", json={"payer_user_id": 2}, headers=member))
        report = checked(client.get(report_path, headers=admin))
        assert report["total_jpy"] == 250 and report["adjustment_jpy"] == -50
        assert report["payments"][0]["user_id"] == 2
        assert (
            checked(client.get("/reports/monthly?month=2026-10", headers=admin))["wallet_mode"]
            == "single"
        )

        view = checked(client.get(settlement_path, headers=admin))
        assert view["can_confirm"]
        payload = {"month": month, "calculation_token": view["calculation_token"]}
        assert client.post("/settlements/confirm", json=payload, headers=member).status_code == 403
        closed = checked(client.post("/settlements/confirm", json=payload, headers=admin))
        assert closed["proposals"] == [{"from_user_id": 1, "to_user_id": 2, "amount_jpy": 125}]
        assert client.delete(path, headers=admin).status_code == 409
        pending = checked(
            client.post(
                "/settlement-transfers",
                headers=admin,
                json={
                    "month": month,
                    "from_user_id": 1,
                    "to_user_id": 2,
                    "amount_jpy": 125,
                    "transferred_at": "2026-11-28T12:00:00+09:00",
                },
            ),
            201,
        )
        assert [
            row["remaining_jpy"]
            for row in checked(client.get(settlement_path, headers=member))["members"]
        ] == [-125, 125]
        checked(
            client.post(
                f"/settlement-transfers/{pending['transfers'][0]['id']}/confirm", headers=member
            )
        )
        settled = checked(client.get(settlement_path, headers=member))
        assert [row["remaining_jpy"] for row in settled["members"]] == [0, 0]

    month = "2026-12"
    archive = create_backup(str(app.state.engine.url), images, tmp_path / "backup.zip")
    restored = restore_backup(archive, tmp_path / "restored")
    url = f"sqlite:///{(restored / 'household.db').as_posix()}"
    recovered = create_app(
        url, "another-test-secret-at-least-32-bytes", image_directory=restored / "receipts"
    )
    with TestClient(recovered) as client:
        assert client.get(settlement_path, headers=member).status_code == 401
        member = sign_in(client, "member")
        assert (
            checked(client.get(settlement_path, headers=member))["transfers"]
            == settled["transfers"]
        )
        assert checked(client.get(report_path, headers=member))["month_locked"]
        later = checked(client.get("/reports/monthly?month=2026-12", headers=member))
        assert (later["total_jpy"], later["previous_total_jpy"]) == (0, 250)
        assert client.get(f"{path}/image", headers=member).content == image
