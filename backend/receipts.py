import unicodedata

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.models import (
    Category,
    CategoryRule,
    Receipt,
    ReceiptItem,
    ReceiptPayment,
    SettlementMember,
    SettlementMonth,
    StoreCategoryRule,
    User,
)
from backend.receipt_schemas import SUMMARY_ITEM_NAME, ItemView, ReceiptPatch, ReceiptView
from backend.settlement_service import receipt_settlement_amount
from backend.wallets import ensure_month, wallet_mode


def normalize(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def get_receipt(db: Session, receipt_id: int) -> Receipt:
    receipt = db.get(Receipt, receipt_id)
    if receipt is None:
        raise HTTPException(404, "レシートが見つかりません")
    return receipt


def items_for(db: Session, receipt_id: int) -> list[ReceiptItem]:
    return list(
        db.scalars(
            select(ReceiptItem)
            .where(ReceiptItem.receipt_id == receipt_id)
            .order_by(ReceiptItem.line_no)
        )
    )


def ensure_unlocked(db: Session, purchase_date):
    if purchase_date is not None:
        month = db.get(SettlementMonth, purchase_date.isoformat()[:7])
        if month is not None and month.status == "confirmed":
            raise HTTPException(409, "精算確定済みの月です。先に確定を解除してください")


def ensure_idle(receipt: Receipt):
    if receipt.ocr_status in {"pending", "processing"}:
        raise HTTPException(409, "OCR処理中です。完了してから操作してください")


def suggest_category(db: Session, name: str, store: str | None) -> int | None:
    for key in [normalize(store), None] if store else [None]:
        rule = db.scalar(
            select(CategoryRule)
            .join(Category)
            .where(
                CategoryRule.normalized_name == normalize(name),
                CategoryRule.store_key == key,
                Category.is_active.is_(True),
            )
        )
        if rule:
            return rule.category_id
    return None


def suggest_store_category(db: Session, store: str | None) -> int | None:
    if not store:
        return None
    return db.scalar(
        select(StoreCategoryRule.category_id)
        .join(Category)
        .where(StoreCategoryRule.store_key == normalize(store), Category.is_active.is_(True))
    )


def view(db: Session, receipt: Receipt) -> ReceiptView:
    items = items_for(db, receipt.id)
    payment = db.get(ReceiptPayment, receipt.id)
    item_sum = sum(item.amount_jpy for item in items)
    month = (
        db.get(SettlementMonth, receipt.purchase_date.isoformat()[:7])
        if receipt.purchase_date
        else None
    )
    return ReceiptView(
        wallet_mode=wallet_mode(db, receipt.purchase_date.isoformat()[:7])
        if receipt.purchase_date
        else "single",
        month_locked=bool(month and month.status == "confirmed"),
        id=receipt.id,
        purchase_date=receipt.purchase_date,
        store_name=receipt.store_name,
        total_jpy=receipt.total_jpy,
        status=receipt.status,
        ocr_status=receipt.ocr_status,
        ocr_provider=receipt.ocr_provider,
        created_by=receipt.created_by,
        image_available=receipt.image_path is not None,
        items=[ItemView.model_validate(item) for item in items],
        entry_mode=receipt.entry_mode,
        summary_label=receipt.summary_label,
        summary_category_id=receipt.summary_category_id,
        detail_candidates=(
            (receipt.detail_candidates or []) if receipt.entry_mode == "summary" else []
        ),
        item_sum_jpy=item_sum,
        difference_jpy=None if receipt.total_jpy is None else receipt.total_jpy - item_sum,
        payer_user_id=payment.payer_user_id if payment else None,
    )


def require_payer_permission(
    db: Session, actor: User, requested_id: int | None, receipt: Receipt | None = None
):
    if actor.is_admin:
        return
    if requested_id is not None and requested_id != actor.id:
        raise HTTPException(403, "支払者に自分以外を指定できるのは管理者だけです")
    if receipt is not None:
        recorded = db.get(ReceiptPayment, receipt.id)
        if recorded is not None and recorded.payer_user_id != actor.id:
            raise HTTPException(403, "他の人の支払者記録を変更できるのは管理者だけです")


def apply_patch(db: Session, receipt: Receipt, patch: ReceiptPatch):
    ensure_idle(receipt)
    was_confirmed = receipt.status == "confirmed"
    was_summary = was_confirmed and receipt.entry_mode == "summary"
    previous_summary = receipt.summary_category_id if receipt.entry_mode == "summary" else None
    if was_confirmed:
        ensure_unlocked(db, receipt.purchase_date)
    # Keep cross-table validation in the transaction; avoid premature CHECK failures
    # when a confirmed row temporarily has incomplete values during an edit.
    if was_confirmed:
        receipt.status = "draft"
    if not was_confirmed and "payer_user_id" in patch.model_fields_set:
        raise HTTPException(422, "支払者は確定時に指定してください")
    values = patch.model_dump(exclude_unset=True, exclude={"items", "payer_user_id"})
    ensure_unlocked(db, values.get("purchase_date", receipt.purchase_date))
    if "entry_mode" in values and values["entry_mode"] is None:
        raise HTTPException(422, "明細の登録方法を指定してください")
    if was_summary and values.get("entry_mode") == "items" and patch.items is None:
        raise HTTPException(422, "品目別の明細を指定してください")
    if (
        "summary_category_id" in values
        and values.get("entry_mode", receipt.entry_mode) != "summary"
    ):
        raise HTTPException(422, "合計のカテゴリは合計表示で指定してください")
    if values.get("summary_category_id") is not None:
        category = db.get(Category, values["summary_category_id"])
        if category is None or (
            not category.is_active and not (was_confirmed and category.id == previous_summary)
        ):
            raise HTTPException(422, "合計に有効なカテゴリを指定してください")
    for key, value in values.items():
        setattr(receipt, key, value)
    if "items" in patch.model_fields_set:
        if patch.items is None:
            raise HTTPException(422, "itemsは配列で指定してください")
        old_categories = {item.category_id for item in items_for(db, receipt.id)}
        for item in patch.items:
            if item.category_id is not None:
                category = db.get(Category, item.category_id)
                if category is None or (
                    not category.is_active and item.category_id not in old_categories
                ):
                    raise HTTPException(422, "有効なカテゴリを指定してください")
        db.execute(delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt.id))
        db.add_all(
            [
                ReceiptItem(receipt_id=receipt.id, line_no=index, **item.model_dump())
                for index, item in enumerate(patch.items, start=1)
            ]
        )
    db.flush()
    # Confirmed receipts stay confirmed, with the same validation and atomic payment update.
    if was_confirmed:
        payment = db.get(ReceiptPayment, receipt.id)
        payer_id = payment.payer_user_id if payment else None
        if "payer_user_id" in patch.model_fields_set:
            payer_id = patch.payer_user_id
        validate_confirmation(
            db,
            receipt,
            payer_id,
            payer_was_selected="payer_user_id" in patch.model_fields_set,
            allow_inactive_summary=(
                previous_summary is not None and previous_summary == receipt.summary_category_id
            ),
            keep_detail_candidates=was_summary and "items" not in patch.model_fields_set,
        )
        receipt.status = "confirmed"


def validate_confirmation(
    db: Session,
    receipt: Receipt,
    payer_id: int | None,
    *,
    payer_was_selected: bool = True,
    allow_inactive_summary: bool = False,
    keep_detail_candidates: bool = False,
):
    ensure_idle(receipt)
    ensure_unlocked(db, receipt.purchase_date)
    items = items_for(db, receipt.id)
    if not receipt.purchase_date or not receipt.store_name or receipt.total_jpy is None:
        raise HTTPException(422, "購入日・店舗・合計額を指定してください")
    if receipt.entry_mode == "summary":
        category = (
            db.get(Category, receipt.summary_category_id) if receipt.summary_category_id else None
        )
        if category is None or (not category.is_active and not allow_inactive_summary):
            raise HTTPException(422, "合計に有効なカテゴリを指定してください")
        name = receipt.summary_label or SUMMARY_ITEM_NAME
        only_total = (
            len(items) == 1
            and items[0].kind == "product"
            and items[0].name == name
            and items[0].amount_jpy == receipt.total_jpy
        )
        if not keep_detail_candidates and items and not only_total:
            receipt.detail_candidates = [
                ItemView.model_validate(item).model_dump(exclude={"id", "line_no"})
                for item in items
            ]
        if len(items) == 1 and items[0].kind == "product":
            items[0].name = name
            items[0].amount_jpy = receipt.total_jpy
            items[0].category_id = category.id
        else:
            db.execute(delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt.id))
            items = [
                ReceiptItem(
                    receipt_id=receipt.id,
                    line_no=1,
                    name=name,
                    amount_jpy=receipt.total_jpy,
                    kind="product",
                    category_id=category.id,
                )
            ]
            db.add(items[0])
        db.flush()
    if not items or not any(item.kind == "product" for item in items):
        raise HTTPException(422, "商品明細を1件以上登録してください")
    if sum(item.amount_jpy for item in items) != receipt.total_jpy:
        raise HTTPException(422, "明細合計とレシート合計が一致していません")
    if any(item.kind == "product" and item.category_id is None for item in items):
        raise HTTPException(422, "すべての商品にカテゴリを指定してください")
    key = receipt.purchase_date.isoformat()[:7]
    month = ensure_month(db, key)
    payment = db.get(ReceiptPayment, receipt.id)
    if payer_id is None:
        if month.wallet_mode == "multiple":
            raise HTTPException(422, "別財布では有効な支払者を指定してください")
        if payment is not None:
            db.delete(payment)
        return
    if (
        payer_was_selected
        and month.wallet_mode == "single"
        and not db.scalar(
            select(Category.id)
            .where(
                Category.id.in_([item.category_id for item in items if item.kind == "product"]),
                Category.include_in_settlement.is_(False),
            )
            .limit(1)
        )
    ):
        raise HTTPException(422, "共通財布では個人支出があるレシートだけ支払者を指定できます")
    payer = db.get(User, payer_id)
    if payer is None or (
        not payer.is_active and (payment is None or payment.payer_user_id != payer_id)
    ):
        raise HTTPException(422, "有効な支払者を指定してください")
    if (
        month.wallet_mode == "multiple"
        and receipt_settlement_amount(db, receipt.id, receipt.total_jpy) > 0
        and db.get(SettlementMember, (key, payer.id)) is None
    ):
        raise HTTPException(422, "支払者を対象月の精算参加者に追加してください")
    if payment is None:
        db.add(
            ReceiptPayment(
                receipt_id=receipt.id, payer_user_id=payer.id, amount_jpy=receipt.total_jpy
            )
        )
    else:
        payment.payer_user_id = payer.id
        payment.amount_jpy = receipt.total_jpy


def learn_categories(db: Session, receipt: Receipt, user_id: int):
    store = normalize(receipt.store_name or "")
    if not store:
        return
    if receipt.entry_mode == "summary":
        category_id = receipt.summary_category_id
        if category_id is None:
            return
        rule = db.get(StoreCategoryRule, store)
        if rule is None:
            db.add(StoreCategoryRule(store_key=store, category_id=category_id, updated_by=user_id))
        else:
            rule.category_id, rule.updated_by = category_id, user_id
        return
    # Store-specific rules avoid changing another shop's identically named product.
    for item in items_for(db, receipt.id):
        if item.kind != "product" or item.category_id is None:
            continue
        name = normalize(item.name)
        if not name:
            continue
        rule = db.scalar(
            select(CategoryRule).where(
                CategoryRule.normalized_name == name, CategoryRule.store_key == store
            )
        )
        if rule is None:
            db.add(
                CategoryRule(
                    normalized_name=name,
                    store_key=store,
                    category_id=item.category_id,
                    updated_by=user_id,
                )
            )
        else:
            rule.category_id, rule.updated_by = item.category_id, user_id
        db.flush()
