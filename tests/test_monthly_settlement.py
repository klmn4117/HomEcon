from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import (
    Receipt,
    ReceiptItem,
    ReceiptPayment,
    SettlementMember,
    SettlementMonth,
    User,
)

MONTH = "2026-11"


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("backend.wallets.current_month", lambda: MONTH)


@pytest.fixture
def household(app):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month=MONTH, wallet_mode="multiple"))
        ids = []
        for payer, amount in [(1, 35000), (2, 15000)]:
            row = Receipt(
                purchase_date=date(2026, 11, 15),
                store_name="スーパー",
                total_jpy=amount,
                created_by=payer,
                status="confirmed",
                ocr_status="review",
            )
            db.add(row)
            db.flush()
            db.add(
                ReceiptItem(
                    receipt_id=row.id, line_no=1, name="共同支出", amount_jpy=amount, category_id=1
                )
            )
            db.add(ReceiptPayment(receipt_id=row.id, payer_user_id=payer, amount_jpy=amount))
            ids.append(row.id)
        db.commit()
    return ids


def state(client, headers, month=MONTH):
    response = client.get(f"/settlements/monthly?month={month}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, headers, view=None):
    view = view or state(client, headers)
    return client.post(
        "/settlements/confirm",
        json={"month": view["month"], "calculation_token": view["calculation_token"]},
        headers=headers,
    )


def transfer(client, headers, amount=10000, sender=2, recipient=1):
    return client.post(
        "/settlement-transfers",
        json={
            "month": MONTH,
            "from_user_id": sender,
            "to_user_id": recipient,
            "amount_jpy": amount,
            "transferred_at": "2026-11-01T12:00:00+09:00",
        },
        headers=headers,
    )


def test_snapshot_lock_unlock_and_recalculation(app, client, admin_headers, household):
    preview = state(client, admin_headers)
    assert preview["can_confirm"]
    assert [row["net_jpy"] for row in preview["members"]] == [10000, -10000]
    assert preview["payment_plan"] == [
        {"from_user_id": 2, "to_user_id": 1, "amount_jpy": 10000}
    ]
    with Session(app.state.engine) as db:
        assert db.scalar(select(func.count()).select_from(SettlementMember)) == 0
    response = confirm(client, admin_headers, preview)
    assert response.status_code == 200, response.text
    assert response.json()["proposals"] == [
        {"from_user_id": 2, "to_user_id": 1, "amount_jpy": 10000}
    ]
    assert (
        client.patch(
            f"/receipts/{household[0]}", json={"store_name": "変更"}, headers=admin_headers
        ).status_code
        == 409
    )
    assert client.delete(f"/receipts/{household[0]}", headers=admin_headers).status_code == 409
    assert (
        client.post("/settlements/unlock", json={"month": MONTH}, headers=admin_headers).status_code
        == 200
    )
    assert (
        client.patch(
            f"/receipts/{household[0]}",
            json={
                "total_jpy": 45000,
                "items": [{"name": "共同支出", "amount_jpy": 45000, "category_id": 1}],
            },
            headers=admin_headers,
        ).status_code
        == 200
    )
    assert [row["net_jpy"] for row in state(client, admin_headers)["members"]] == [15000, -15000]
    assert confirm(client, admin_headers).status_code == 200


def test_preview_token_rejects_changed_receipts(client, admin_headers, household):
    preview = state(client, admin_headers)
    assert (
        client.patch(
            f"/receipts/{household[0]}",
            json={
                "total_jpy": 35001,
                "items": [{"name": "共同支出", "amount_jpy": 35001, "category_id": 1}],
            },
            headers=admin_headers,
        ).status_code
        == 200
    )
    assert confirm(client, admin_headers, preview).status_code == 409
    assert state(client, admin_headers)["status"] == "unconfirmed"


def test_weighted_members_are_saved_and_locked(client, admin_headers, household):
    before = state(client, admin_headers)
    response = client.put(
        f"/settlements/{MONTH}/members",
        json={
            "calculation_token": before["calculation_token"],
            "members": [{"user_id": 1, "weight": "3"}, {"user_id": 2, "weight": "1"}],
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert [row["owed_jpy"] for row in response.json()["members"]] == [37500, 12500]
    assert (
        client.put(
            f"/settlements/{MONTH}/members",
            json={
                "calculation_token": before["calculation_token"],
                "members": [{"user_id": 1, "weight": "1"}],
            },
            headers=admin_headers,
        ).status_code
        == 409
    )
    assert confirm(client, admin_headers).status_code == 200
    now = state(client, admin_headers)
    assert (
        client.put(
            f"/settlements/{MONTH}/members",
            json={
                "calculation_token": now["calculation_token"],
                "members": [{"user_id": 1, "weight": "1"}, {"user_id": 2, "weight": "1"}],
            },
            headers=admin_headers,
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    "members",
    [
        [],
        [{"user_id": 1, "weight": 0}],
        [{"user_id": 1, "weight": "NaN"}],
        [{"user_id": 1, "weight": "0.0000001"}],
        [{"user_id": 1, "weight": 1}, {"user_id": 1, "weight": 2}],
        [{"user_id": 999, "weight": 1}],
        [{"user_id": 1, "weight": 1}],
    ],
)
def test_invalid_member_changes(client, admin_headers, household, members):
    view = state(client, admin_headers)
    response = client.put(
        f"/settlements/{MONTH}/members",
        json={"calculation_token": view["calculation_token"], "members": members},
        headers=admin_headers,
    )
    assert response.status_code == 422, response.text
    assert len(state(client, admin_headers)["members"]) == 2


def test_drafts_and_future_month_cannot_be_locked(app, client, admin_headers, household):
    with Session(app.state.engine) as db:
        row = Receipt(purchase_date=date(2026, 11, 30), created_by=1, ocr_status="failed")
        db.add(row)
        db.commit()
        rid = row.id
    assert not state(client, admin_headers)["can_confirm"]
    assert confirm(client, admin_headers).status_code == 409
    client.delete(f"/receipts/{rid}", headers=admin_headers)
    assert state(client, admin_headers)["can_confirm"]
    client.patch("/settings/wallet", json={"mode": "multiple"}, headers=admin_headers)
    assert (
        confirm(client, admin_headers, state(client, admin_headers, "2026-12")).status_code == 409
    )


def test_pending_transfer_reserves_amount_but_only_confirmation_changes_balance(
    client, admin_headers, household
):
    assert transfer(client, admin_headers).status_code == 409
    assert confirm(client, admin_headers).status_code == 200
    response = transfer(client, admin_headers, 4000)
    assert response.status_code == 201, response.text
    view = response.json()
    assert [row["remaining_jpy"] for row in view["members"]] == [10000, -10000]
    assert view["proposals"][0]["amount_jpy"] == 6000
    assert view["payment_plan"] == view["proposals"]
    assert transfer(client, admin_headers, 6001).status_code == 422
    tid = view["transfers"][0]["id"]
    response = client.post(f"/settlement-transfers/{tid}/confirm", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert [row["remaining_jpy"] for row in response.json()["members"]] == [6000, -6000]
    assert (
        client.post(f"/settlement-transfers/{tid}/confirm", headers=admin_headers).status_code
        == 409
    )
    assert client.delete(f"/settlement-transfers/{tid}", headers=admin_headers).status_code == 409


def test_unlock_keeps_transfers_and_reconfirmation_refuses_overpayment(
    client, admin_headers, household
):
    confirm(client, admin_headers)
    view = transfer(client, admin_headers).json()
    tid = view["transfers"][0]["id"]
    client.post(f"/settlement-transfers/{tid}/confirm", headers=admin_headers)
    unlocked = client.post(
        "/settlements/unlock", json={"month": MONTH}, headers=admin_headers
    ).json()
    assert unlocked["transfers"][0]["id"] == tid
    assert (
        client.post(f"/settlement-transfers/{tid}/confirm", headers=admin_headers).status_code
        == 409
    )
    assert (
        client.patch(
            f"/receipts/{household[0]}",
            json={
                "total_jpy": 20000,
                "items": [{"name": "共同支出", "amount_jpy": 20000, "category_id": 1}],
            },
            headers=admin_headers,
        ).status_code
        == 200
    )
    view = state(client, admin_headers)
    assert view["issues"] and view["transfers"][0]["status"] == "confirmed"
    assert confirm(client, admin_headers).status_code == 409
    assert (
        client.patch(
            f"/receipts/{household[0]}",
            json={
                "total_jpy": 45000,
                "items": [{"name": "共同支出", "amount_jpy": 45000, "category_id": 1}],
            },
            headers=admin_headers,
        ).status_code
        == 200
    )
    view = confirm(client, admin_headers).json()
    assert view["status"] == "confirmed"
    assert [row["remaining_jpy"] for row in view["members"]] == [5000, -5000]


def test_sender_and_receiver_permissions(client, admin_headers, household):
    token = client.post(
        "/auth/login", json={"username": "member", "password": "test-password-123"}
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    view = state(client, headers)
    assert confirm(client, headers, view).status_code == 403
    assert (
        client.post("/settlements/unlock", json={"month": MONTH}, headers=headers).status_code
        == 403
    )
    assert (
        client.put(
            f"/settlements/{MONTH}/members",
            json={
                "calculation_token": view["calculation_token"],
                "members": [{"user_id": 1, "weight": 1}],
            },
            headers=headers,
        ).status_code
        == 403
    )
    confirm(client, admin_headers)
    assert transfer(client, headers, 100, sender=1, recipient=2).status_code == 403
    view = transfer(client, headers, 100).json()
    tid = view["transfers"][0]["id"]
    assert client.post(f"/settlement-transfers/{tid}/confirm", headers=headers).status_code == 403
    assert client.delete(f"/settlement-transfers/{tid}", headers=headers).status_code == 204
    assert state(client, headers)["proposals"][0]["amount_jpy"] == 10000


def test_common_wallet_and_auth(client, admin_headers):
    assert client.get(f"/settlements/monthly?month={MONTH}").status_code == 401
    view = state(client, admin_headers)
    assert view["wallet_mode"] == "single" and not view["members"]
    assert confirm(client, admin_headers, view).status_code == 409


@pytest.mark.parametrize(
    "amount,sender,recipient",
    [(0, 2, 1), (1.5, 2, 1), (True, 2, 1), (10001, 2, 1), (100, 1, 2), (100, 2, 2), (100, 2, 999)],
)
def test_invalid_transfer(client, admin_headers, household, amount, sender, recipient):
    confirm(client, admin_headers)
    assert transfer(client, admin_headers, amount, sender, recipient).status_code == 422
    assert state(client, admin_headers)["transfers"] == []


def test_zero_spend_members_and_three_person_plan(app, client, admin_headers, household):
    with Session(app.state.engine) as db:
        db.add(User(id=3, username="third", display_name="3人目", password_hash="unused"))
        db.commit()
    preview = state(client, admin_headers)
    assert sum(row["net_jpy"] for row in preview["members"]) == 0
    assert sum(row["owed_jpy"] for row in preview["members"]) == 50000
    assert [row["owed_jpy"] for row in preview["members"]] == [16667, 16667, 16666]
    locked = confirm(client, admin_headers).json()
    assert locked["proposals"] == [
        {"from_user_id": 2, "to_user_id": 1, "amount_jpy": 1667},
        {"from_user_id": 3, "to_user_id": 1, "amount_jpy": 16666},
    ]
