from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp(), onupdate=func.current_timestamp()
    )


class User(Timestamps, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(Text)
    is_admin: Mapped[bool] = mapped_column(Boolean(create_constraint=True), default=False)
    is_active: Mapped[bool] = mapped_column(Boolean(create_constraint=True), default=True)
    __table_args__ = (
        CheckConstraint("length(trim(username)) > 0"),
        CheckConstraint("length(trim(display_name)) > 0"),
    )


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean(create_constraint=True), default=True)
    include_in_settlement: Mapped[bool] = mapped_column(Boolean, server_default="1", default=True)
    __table_args__ = (CheckConstraint("length(trim(name)) > 0"),)


class Receipt(Timestamps, Base):
    __tablename__ = "receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_date: Mapped[date | None] = mapped_column(Date)
    store_name: Mapped[str | None] = mapped_column(Text)
    entry_mode: Mapped[str | None] = mapped_column(String(10))
    summary_label: Mapped[str | None] = mapped_column(String(30))
    summary_category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
    detail_candidates: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True))
    total_jpy: Mapped[int | None] = mapped_column(Integer)
    image_path: Mapped[str | None] = mapped_column(Text)
    ocr_provider: Mapped[str | None] = mapped_column(String(80))
    ocr_status: Mapped[str] = mapped_column(String(20), default="pending")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'confirmed')"),
        CheckConstraint("ocr_status IN ('pending', 'processing', 'review', 'failed', 'completed')"),
        CheckConstraint("total_jpy IS NULL OR (typeof(total_jpy) = 'integer' AND total_jpy >= 0)"),
        CheckConstraint(
            "status != 'confirmed' OR (purchase_date IS NOT NULL "
            "AND length(trim(store_name)) > 0 AND store_name IS NOT NULL "
            "AND total_jpy IS NOT NULL)"
        ),
        Index("ix_receipts_date_status", "purchase_date", "status"),
    )


class ReceiptDetailEdit(Base):
    __tablename__ = "receipt_detail_edits"
    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("receipts.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    base_revision: Mapped[str] = mapped_column(String(64))
    draft: Mapped[dict] = mapped_column(JSON)
    ocr_status: Mapped[str] = mapped_column(String(20), default="idle")
    ocr_job: Mapped[str | None] = mapped_column(String(32))
    candidates: Mapped[list[dict]] = mapped_column(JSON, default=list)


class ReceiptItem(Base):
    __tablename__ = "receipt_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("receipts.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    amount_jpy: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20), default="product")
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT")
    )
    __table_args__ = (
        UniqueConstraint("receipt_id", "line_no"),
        CheckConstraint("line_no > 0"),
        CheckConstraint("length(trim(name)) > 0"),
        CheckConstraint("typeof(amount_jpy) = 'integer'"),
        CheckConstraint("kind IN ('product', 'adjustment')"),
        CheckConstraint("kind != 'product' OR amount_jpy >= 0"),
        CheckConstraint("kind != 'adjustment' OR category_id IS NULL"),
    )


class ReceiptPayment(Base):
    __tablename__ = "receipt_payments"
    receipt_id: Mapped[int] = mapped_column(
        ForeignKey("receipts.id", ondelete="CASCADE"), primary_key=True
    )
    payer_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    amount_jpy: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        CheckConstraint("typeof(amount_jpy) = 'integer' AND amount_jpy >= 0"),
        Index("ix_receipt_payments_payer", "payer_user_id"),
    )


class CategoryRule(Timestamps, Base):
    __tablename__ = "category_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    normalized_name: Mapped[str] = mapped_column(Text)
    store_key: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"))
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    __table_args__ = (
        CheckConstraint("length(normalized_name) > 0"),
        CheckConstraint("store_key IS NULL OR length(store_key) > 0"),
        Index(
            "uq_category_rules_store",
            "normalized_name",
            "store_key",
            unique=True,
            sqlite_where=text("store_key IS NOT NULL"),
        ),
        Index(
            "uq_category_rules_global",
            "normalized_name",
            unique=True,
            sqlite_where=text("store_key IS NULL"),
        ),
    )


class StoreCategoryRule(Timestamps, Base):
    __tablename__ = "store_category_rules"
    store_key: Mapped[str] = mapped_column(Text, primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="RESTRICT"))
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    __table_args__ = (CheckConstraint("length(store_key) > 0"),)


class SettlementMonth(Base):
    __tablename__ = "settlement_months"
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    wallet_mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="unconfirmed")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    __table_args__ = (
        CheckConstraint(
            "month GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' "
            "AND substr(month, 6, 2) BETWEEN '01' AND '12'"
        ),
        CheckConstraint("wallet_mode IN ('single', 'multiple')"),
        CheckConstraint("status IN ('unconfirmed', 'confirmed')"),
        CheckConstraint(
            "status != 'confirmed' OR (wallet_mode = 'multiple' "
            "AND confirmed_at IS NOT NULL AND confirmed_by IS NOT NULL)"
        ),
    )


class SettlementMember(Base):
    __tablename__ = "settlement_members"
    month: Mapped[str] = mapped_column(
        ForeignKey("settlement_months.month", ondelete="RESTRICT"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    weight: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal(1))
    paid_jpy: Mapped[int] = mapped_column(Integer, default=0)
    owed_jpy: Mapped[int] = mapped_column(Integer, default=0)
    net_jpy: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (
        CheckConstraint("weight >= 0", name="ck_settlement_members_weight_nonnegative"),
        CheckConstraint("typeof(paid_jpy) = 'integer' AND paid_jpy >= 0"),
        CheckConstraint("typeof(owed_jpy) = 'integer' AND owed_jpy >= 0"),
        CheckConstraint("typeof(net_jpy) = 'integer' AND net_jpy = paid_jpy - owed_jpy"),
    )


class SettlementTransfer(Timestamps, Base):
    __tablename__ = "settlement_transfers"
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[str] = mapped_column(ForeignKey("settlement_months.month", ondelete="RESTRICT"))
    from_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    to_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    amount_jpy: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    transferred_at: Mapped[datetime] = mapped_column(DateTime)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (
        CheckConstraint("from_user_id != to_user_id"),
        CheckConstraint("typeof(amount_jpy) = 'integer' AND amount_jpy > 0"),
        CheckConstraint("status IN ('pending', 'confirmed')"),
        CheckConstraint("status != 'confirmed' OR confirmed_at IS NOT NULL"),
        Index("ix_settlement_transfers_month_status", "month", "status"),
    )
