from datetime import date

import pytest
from sqlalchemy.orm import Session

from backend.models import CategoryRule, Receipt, ReceiptItem
from backend.receipts import suggest_category


def test_category_revision_order_and_duplicate_name(client, admin_headers):
    created = client.post(
        "/categories", json={"name": "追加", "sort_order": -10}, headers=admin_headers
    ).json()
    assert client.get("/categories", headers=admin_headers).json()[0]["id"] == created["id"]
    body = {"name": "改名", "is_active": False, "expected_revision": created["revision"]}
    saved = client.patch(f"/categories/{created['id']}", json=body, headers=admin_headers)
    assert saved.status_code == 200
    assert saved.json()["revision"] != created["revision"]
    assert (
        client.patch(f"/categories/{created['id']}", json=body, headers=admin_headers).status_code
        == 409
    )
    assert (
        client.post("/categories", json={"name": "改名"}, headers=admin_headers).status_code == 409
    )
    assert created["id"] not in [
        c["id"] for c in client.get("/categories", headers=admin_headers).json()
    ]
    assert client.delete(f"/categories/{created['id']}", headers=admin_headers).status_code == 405


@pytest.mark.parametrize(
    "body",
    [
        {"sort_order": 1000001},
        {"sort_order": -1000001},
        {"sort_order": 2.5},
        {"sort_order": True},
        {"is_active": "false"},
        {"name": " "},
        {"sort_order": None},
    ],
)
def test_invalid_category_settings(client, admin_headers, body):
    assert client.patch("/categories/1", json=body, headers=admin_headers).status_code == 422


def test_disabled_category_keeps_history_and_learning_can_resume(client, app, admin_headers):
    with Session(app.state.engine) as db:
        receipt = Receipt(
            purchase_date=date(2026, 11, 1),
            store_name="店",
            total_jpy=500,
            status="confirmed",
            ocr_status="completed",
            created_by=1,
        )
        db.add(receipt)
        db.flush()
        rid = receipt.id
        db.add(
            ReceiptItem(
                receipt_id=rid,
                line_no=1,
                name="牛乳",
                amount_jpy=500,
                kind="product",
                category_id=1,
            )
        )
        db.add(CategoryRule(normalized_name="牛乳", store_key=None, category_id=1, updated_by=1))
        db.commit()
        assert suggest_category(db, "牛乳", None) == 1
    result = client.patch(
        "/categories/1", json={"name": "食料品", "is_active": False}, headers=admin_headers
    )
    assert result.status_code == 200
    data = client.get("/reports/monthly?month=2026-11", headers=admin_headers).json()
    row = next(c for c in data["categories"] if c["category_id"] == 1)
    assert row == {"category_id": 1, "name": "食料品", "amount_jpy": 500, "is_active": False}
    assert data["total_jpy"] == 500
    receipt = client.get(f"/receipts/{rid}", headers=admin_headers).json()
    assert receipt["items"][0]["category_id"] == 1
    with Session(app.state.engine) as db:
        assert suggest_category(db, "牛乳", None) is None
    assert (
        client.patch("/categories/1", json={"is_active": True}, headers=admin_headers).status_code
        == 200
    )
    with Session(app.state.engine) as db:
        assert suggest_category(db, "牛乳", None) == 1
