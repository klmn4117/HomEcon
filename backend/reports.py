from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from backend.api import DB, CurrentUser
from backend.models import Category, Receipt, ReceiptItem, SettlementMonth, User
from backend.months import month_bounds, previous_month
from backend.settlement_service import payment_rows
from backend.wallets import wallet_mode

router = APIRouter(prefix="/reports", tags=["reports"])


class CategoryTotal(BaseModel):
    category_id: int
    name: str
    amount_jpy: int
    is_active: bool


class PaymentTotal(BaseModel):
    user_id: int
    display_name: str
    amount_jpy: int
    personal_jpy: int = 0


class MonthlyReport(BaseModel):
    month: str
    wallet_mode: Literal["single", "multiple"]
    month_locked: bool
    total_jpy: int
    receipt_count: int
    categories: list[CategoryTotal]
    adjustment_jpy: int
    previous_month: str | None
    previous_total_jpy: int | None
    difference_jpy: int | None
    payments: list[PaymentTotal]
    unassigned_total_jpy: int = 0
    unassigned_personal_jpy: int = 0


def conditions(month: str):
    start, end = month_bounds(month)
    return (
        Receipt.status == "confirmed",
        Receipt.purchase_date >= start,
        Receipt.purchase_date < end,
    )


@router.get("/monthly", response_model=MonthlyReport)
def monthly(db: DB, user: CurrentUser, month: Annotated[str, Query()]):
    filters = conditions(month)
    rows = payment_rows(db, month)
    total = sum(row.eligible_jpy for row in rows)
    count = sum(row.eligible_jpy > 0 or row.total_jpy == 0 for row in rows)
    category_rows = db.execute(
        select(Category.id, Category.name, func.sum(ReceiptItem.amount_jpy), Category.is_active)
        .join(ReceiptItem, ReceiptItem.category_id == Category.id)
        .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
        .where(*filters, ReceiptItem.kind == "product", Category.include_in_settlement.is_(True))
        .group_by(Category.id)
        .order_by(Category.sort_order < 0, Category.sort_order, Category.id)
    ).all()
    # The displayed tax/discount adjustment is only the shared portion.
    adjustment = total - sum(amount for _, _, amount, _ in category_rows)
    prior = previous_month(month)
    previous_total = (
        None if prior is None else sum(row.eligible_jpy for row in payment_rows(db, prior))
    )
    snapshot = db.get(SettlementMonth, month)
    mode = wallet_mode(db, month)
    by_payer: dict[int, tuple[int, int]] = {}
    unassigned_total = unassigned_personal = 0
    for row in rows:
        personal = row.total_jpy - row.eligible_jpy
        if mode == "single" and personal == 0:
            continue
        if row.payer_id is not None and row.recorded_jpy is not None:
            recorded, personal_to_date = by_payer.get(row.payer_id, (0, 0))
            amount = personal if mode == "single" else row.recorded_jpy
            by_payer[row.payer_id] = (recorded + amount, personal_to_date + personal)
        else:
            unassigned_total += personal if mode == "single" else row.total_jpy
            unassigned_personal += personal
    people = db.scalars(select(User).where(User.id.in_(by_payer)).order_by(User.id))
    payments = [
        PaymentTotal(
            user_id=person.id,
            display_name=person.display_name,
            amount_jpy=by_payer[person.id][0],
            personal_jpy=by_payer[person.id][1],
        )
        for person in people
    ]
    return MonthlyReport(
        month=month,
        wallet_mode=mode,
        month_locked=bool(snapshot and snapshot.status == "confirmed"),
        total_jpy=total,
        receipt_count=count,
        categories=[
            CategoryTotal(category_id=cid, name=name, amount_jpy=amount, is_active=active)
            for cid, name, amount, active in category_rows
        ],
        adjustment_jpy=adjustment,
        previous_month=prior,
        previous_total_jpy=previous_total,
        difference_jpy=None if previous_total is None else total - previous_total,
        payments=payments,
        unassigned_total_jpy=unassigned_total,
        unassigned_personal_jpy=unassigned_personal,
    )
