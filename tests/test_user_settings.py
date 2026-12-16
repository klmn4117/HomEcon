from datetime import date

import pytest
from sqlalchemy.orm import Session

from backend.models import Receipt, ReceiptItem, ReceiptPayment, SettlementMember, SettlementMonth


def member_headers(client):
    result = client.post(
        "/auth/login", json={"username": "member", "password": "test-password-123"}
    )
    assert result.status_code == 200
    return {"Authorization": f"Bearer {result.json()['access_token']}"}


def test_user_updates_and_server_side_permission_changes(client, admin_headers):
    member = member_headers(client)
    assert (
        client.patch("/users/2", json={"display_name": "新しい名前"}, headers=member).status_code
        == 403
    )
    response = client.patch(
        "/users/2", json={"display_name": "家族", "is_admin": True}, headers=admin_headers
    )
    assert response.status_code == 200 and response.json()["display_name"] == "家族"
    assert "password" not in response.text
    assert client.post("/categories", json={"name": "追加"}, headers=member).status_code == 201
    assert (
        client.patch("/users/2", json={"is_admin": False}, headers=admin_headers).status_code == 200
    )
    assert client.post("/categories", json={"name": "禁止"}, headers=member).status_code == 403


def test_stopping_user_revokes_sessions_even_after_reactivation(client, admin_headers):
    original = member_headers(client)
    assert (
        client.patch("/users/2", json={"is_active": False}, headers=admin_headers).status_code
        == 200
    )
    assert client.get("/auth/me", headers=original).status_code == 401
    assert (
        client.post(
            "/auth/login", json={"username": "member", "password": "test-password-123"}
        ).status_code
        == 401
    )
    assert (
        client.patch("/users/2", json={"is_active": True}, headers=admin_headers).status_code == 200
    )
    assert client.get("/auth/me", headers=original).status_code == 401
    assert client.get("/auth/me", headers=member_headers(client)).status_code == 200


@pytest.mark.parametrize("body", [{"is_active": False}, {"is_admin": False}])
def test_self_lockout_is_rejected(client, admin_headers, body):
    assert client.patch("/users/1", json=body, headers=admin_headers).status_code == 409
    me = client.get("/auth/me", headers=admin_headers).json()
    assert me["is_active"] and me["is_admin"]
    assert (
        client.patch(
            "/users/1", json={"display_name": "管理者の新しい名前"}, headers=admin_headers
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "body",
    [
        {"display_name": None},
        {"display_name": "  "},
        {"is_admin": "false"},
        {"is_active": 0},
        {"username": "changed"},
        {"password": "changed"},
    ],
)
def test_invalid_user_patch(client, admin_headers, body):
    assert client.patch("/users/2", json=body, headers=admin_headers).status_code == 422


def test_user_missing_and_no_physical_delete(client, admin_headers):
    assert (
        client.patch("/users/999", json={"display_name": "不明"}, headers=admin_headers).status_code
        == 404
    )
    assert client.delete("/users/2", headers=admin_headers).status_code == 405
    assert client.patch("/users/2", json={"display_name": "不明"}).status_code == 401


def test_inactive_payer_keeps_receipt_edit_and_settlement_history(app, client, admin_headers):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2026-11", wallet_mode="multiple"))
        db.flush()
        for uid in (1, 2):
            db.add(SettlementMember(month="2026-11", user_id=uid, weight=1))
        receipt = Receipt(
            purchase_date=date(2026, 11, 30),
            store_name="店舗",
            total_jpy=200,
            created_by=2,
            status="confirmed",
            ocr_status="review",
        )
        db.add(receipt)
        db.flush()
        db.add(
            ReceiptItem(
                receipt_id=receipt.id, line_no=1, name="食品", amount_jpy=200, category_id=1
            )
        )
        db.add(ReceiptPayment(receipt_id=receipt.id, payer_user_id=2, amount_jpy=200))
        db.commit()
        rid = receipt.id
    assert (
        client.patch("/users/2", json={"is_active": False}, headers=admin_headers).status_code
        == 200
    )
    assert (
        client.patch(
            f"/receipts/{rid}", json={"store_name": "店舗名訂正"}, headers=admin_headers
        ).status_code
        == 200
    )
    report = client.get("/reports/monthly?month=2026-11", headers=admin_headers).json()
    assert report["total_jpy"] == 200 and report["payments"][0]["user_id"] == 2
    settlement = client.get("/settlements/monthly?month=2026-11", headers=admin_headers).json()
    assert [row["user_id"] for row in settlement["members"]] == [1, 2]
    assert sum(row["paid_jpy"] for row in settlement["members"]) == 200


def test_new_receipt_cannot_choose_stopped_payer(app, client, admin_headers):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2026-11", wallet_mode="multiple"))
        receipt = Receipt(
            purchase_date=date(2026, 11, 30),
            store_name="店舗",
            total_jpy=200,
            created_by=1,
            status="draft",
            ocr_status="review",
        )
        db.add(receipt)
        db.flush()
        db.add(
            ReceiptItem(
                receipt_id=receipt.id, line_no=1, name="食品", amount_jpy=200, category_id=1
            )
        )
        db.commit()
        rid = receipt.id
    client.patch("/users/2", json={"is_active": False}, headers=admin_headers)
    assert (
        client.post(
            f"/receipts/{rid}/confirm", json={"payer_user_id": 2}, headers=admin_headers
        ).status_code
        == 422
    )


def test_user_revision_prevents_stale_admin_overwrite(client, admin_headers):
    users = client.get("/users", headers=admin_headers).json()
    revision = next(row["revision"] for row in users if row["id"] == 2)
    assert (
        client.patch(
            "/users/2",
            json={"display_name": "先に変更", "expected_revision": revision},
            headers=admin_headers,
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/users/2",
            json={"display_name": "古い画面", "expected_revision": revision},
            headers=admin_headers,
        ).status_code
        == 409
    )
    users = client.get("/users", headers=admin_headers).json()
    assert next(row["display_name"] for row in users if row["id"] == 2) == "先に変更"
