from datetime import date

import pytest
from sqlalchemy.orm import Session

from backend.models import Receipt, ReceiptItem, SettlementMonth


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("backend.wallets.current_month", lambda: "2026-11")


def test_wallet_schedule_defaults_to_next_month_and_keeps_history(app, client, admin_headers):
    response = client.patch("/settings/wallet", json={"mode": "multiple"}, headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["current_mode"] == "single"
    assert response.json()["next_mode"] == "multiple"
    assert (
        client.get("/reports/monthly?month=2026-12", headers=admin_headers).json()["wallet_mode"]
        == "multiple"
    )
    assert (
        client.get("/reports/monthly?month=2026-11", headers=admin_headers).json()["wallet_mode"]
        == "single"
    )
    with Session(app.state.engine) as db:
        row = Receipt(
            purchase_date=date(2026, 12, 1),
            store_name="スーパー",
            total_jpy=100,
            status="draft",
            ocr_status="review",
            created_by=1,
        )
        db.add(row)
        db.flush()
        db.add(
            ReceiptItem(receipt_id=row.id, line_no=1, name="パン", amount_jpy=100, category_id=1)
        )
        db.commit()
        rid = row.id
    assert client.get(f"/receipts/{rid}", headers=admin_headers).json()["wallet_mode"] == "multiple"
    assert (
        client.post(f"/receipts/{rid}/confirm", json={}, headers=admin_headers).status_code == 422
    )
    assert (
        client.post(
            f"/receipts/{rid}/confirm", json={"payer_user_id": 1}, headers=admin_headers
        ).status_code
        == 200
    )
    assert (
        client.patch("/settings/wallet", json={"mode": "single"}, headers=admin_headers).status_code
        == 409
    )
    assert (
        client.patch(
            "/settings/wallet",
            json={"mode": "single", "effective_from": "2027-01"},
            headers=admin_headers,
        ).status_code
        == 200
    )
    assert (
        client.get("/reports/monthly?month=2026-12", headers=admin_headers).json()["wallet_mode"]
        == "multiple"
    )


@pytest.mark.parametrize("month", ["2026-11", "2026-10", "2026-13", "0000-01", "bad"])
def test_past_or_invalid_mode_change(client, admin_headers, month):
    assert (
        client.patch(
            "/settings/wallet",
            json={"mode": "multiple", "effective_from": month},
            headers=admin_headers,
        ).status_code
        == 422
    )


def test_wallet_schedule_requires_admin(client):
    assert client.get("/settings/wallet").status_code == 401
    token = client.post(
        "/auth/login", json={"username": "member", "password": "test-password-123"}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/settings/wallet", headers=headers).status_code == 200
    assert (
        client.patch("/settings/wallet", json={"mode": "multiple"}, headers=headers).status_code
        == 403
    )


def test_future_snapshots_are_not_rewritten(app, client, admin_headers):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2027-02", wallet_mode="single"))
        db.commit()
    response = client.patch("/settings/wallet", json={"mode": "multiple"}, headers=admin_headers)
    assert response.status_code == 409
    assert client.get("/settings/wallet", headers=admin_headers).json()["changes"] == []
