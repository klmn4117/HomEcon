from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from backend.api import DB, CurrentUser
from backend.models import Category, Receipt, ReceiptItem, ReceiptPayment, SettlementMonth, User
from backend.months import month_bounds, previous_month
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
    total, count = db.execute(
        select(func.coalesce(func.sum(Receipt.total_jpy), 0), func.count(Receipt.id)).where(
            *filters
        )
    ).one()
    category_rows = db.execute(
        select(Category.id, Category.name, func.sum(ReceiptItem.amount_jpy), Category.is_active)
        .join(ReceiptItem, ReceiptItem.category_id == Category.id)
        .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
        .where(*filters, ReceiptItem.kind == "product")
        .group_by(Category.id)
        .order_by(Category.sort_order, Category.id)
    ).all()
    adjustment = db.scalar(
        select(func.coalesce(func.sum(ReceiptItem.amount_jpy), 0))
        .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
        .where(*filters, ReceiptItem.kind == "adjustment")
    )
    prior = previous_month(month)
    previous_total = (
        None
        if prior is None
        else db.scalar(
            select(func.coalesce(func.sum(Receipt.total_jpy), 0)).where(*conditions(prior))
        )
    )
    snapshot = db.get(SettlementMonth, month)
    mode = wallet_mode(db, month)
    payments = []
    if mode == "multiple":
        rows = db.execute(
            select(User.id, User.display_name, func.sum(ReceiptPayment.amount_jpy))
            .join(ReceiptPayment, ReceiptPayment.payer_user_id == User.id)
            .join(Receipt, Receipt.id == ReceiptPayment.receipt_id)
            .where(*filters)
            .group_by(User.id)
            .order_by(User.id)
        ).all()
        payments = [
            PaymentTotal(user_id=uid, display_name=name, amount_jpy=amount)
            for uid, name, amount in rows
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
    )
