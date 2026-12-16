from datetime import date

import pytest
from sqlalchemy.orm import Session

from backend.models import Category, Receipt, ReceiptItem, ReceiptPayment, SettlementMonth


def add_receipt(db, when, total, items, *, status="confirmed", payer=None):
    receipt = Receipt(
        purchase_date=when,
        store_name="スーパー",
        total_jpy=total,
        created_by=1,
        status=status,
        ocr_status="review",
    )
    db.add(receipt)
    db.flush()
    for index, (amount, category) in enumerate(items, start=1):
        db.add(
            ReceiptItem(
                receipt_id=receipt.id,
                line_no=index,
                name="明細",
                amount_jpy=amount,
                kind="product" if category else "adjustment",
                category_id=category,
            )
        )
    if payer:
        db.add(ReceiptPayment(receipt_id=receipt.id, payer_user_id=payer, amount_jpy=total))
    return receipt.id


def test_monthly_totals_exclude_drafts_and_do_not_duplicate_receipts(app, client, admin_headers):
    with Session(app.state.engine) as db:
        add_receipt(db, date(2026, 11, 1), 450, [(300, 1), (200, 2), (-50, None)])
        add_receipt(db, date(2026, 11, 30), 100, [(100, 1)])
        add_receipt(db, date(2026, 11, 15), 999, [(999, 1)], status="draft")
        add_receipt(db, date(2026, 10, 31), 400, [(400, 1)])
        add_receipt(db, date(2026, 12, 1), 500, [(500, 1)])
        db.get(Category, 2).is_active = False
        db.commit()
    report = client.get("/reports/monthly?month=2026-11", headers=admin_headers).json()
    assert report["total_jpy"] == 550 and report["receipt_count"] == 2
    assert [row["amount_jpy"] for row in report["categories"]] == [400, 200]
    assert report["categories"][1]["is_active"] is False
    assert report["adjustment_jpy"] == -50
    assert report["previous_total_jpy"] == 400 and report["difference_jpy"] == 150
    assert report["payments"] == []


def test_payment_totals_follow_the_historical_month_mode(app, client, admin_headers):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2026-11", wallet_mode="multiple"))
        add_receipt(db, date(2026, 11, 1), 300, [(300, 1)], payer=1)
        add_receipt(db, date(2026, 11, 2), 200, [(200, 1)], payer=2)
        add_receipt(db, date(2026, 11, 3), 50, [(50, 1)], status="draft", payer=1)
        db.commit()
    report = client.get("/reports/monthly?month=2026-11", headers=admin_headers).json()
    assert report["wallet_mode"] == "multiple"
    assert [(p["user_id"], p["amount_jpy"]) for p in report["payments"]] == [(1, 300), (2, 200)]


def test_empty_month_and_year_boundaries(client, admin_headers):
    report = client.get("/reports/monthly?month=2026-01", headers=admin_headers).json()
    assert report["total_jpy"] == 0 and report["categories"] == []
    assert report["previous_month"] == "2025-12" and report["previous_total_jpy"] == 0
    report = client.get("/reports/monthly?month=0001-01", headers=admin_headers).json()
    assert report["previous_month"] is None and report["difference_jpy"] is None


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "0000-01", "9999-12", "26-11", "garbage"])
def test_invalid_month(client, admin_headers, month):
    assert client.get(f"/reports/monthly?month={month}", headers=admin_headers).status_code == 422


def test_report_auth_required(client):
    assert client.get("/reports/monthly?month=2026-11").status_code == 401


def test_category_drilldown_returns_each_confirmed_receipt_once(app, client, admin_headers):
    with Session(app.state.engine) as db:
        matching = add_receipt(db, date(2026, 11, 30), 200, [(100, 1), (100, 1)])
        add_receipt(db, date(2026, 11, 30), 300, [(300, 2)])
        add_receipt(db, date(2026, 11, 30), 400, [(400, 1)], status="draft")
        db.commit()
    result = client.get(
        "/receipts?month=2026-11&category_id=1&status=confirmed", headers=admin_headers
    )
    assert result.status_code == 200
    assert [row["id"] for row in result.json()] == [matching]
