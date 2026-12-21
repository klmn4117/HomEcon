import asyncio
import logging
from pathlib import Path
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.api import DB, CurrentUser, commit
from backend.images import MAX_IMAGE_BYTES, image_path, store_image
from backend.models import Category, Receipt, ReceiptDetailEdit, ReceiptItem
from backend.months import month_bounds
from backend.ocr import DINING_ITEM_NAME, OCR_TIMEOUT_SECONDS, ReceiptData
from backend.receipt_schemas import (
    SUMMARY_ITEM_NAME,
    Confirmation,
    DetailDraftSave,
    DetailEditView,
    ManualReceiptCreate,
    ReceiptPatch,
    ReceiptView,
)
from backend.receipts import (
    apply_patch,
    ensure_idle,
    ensure_unlocked,
    get_receipt,
    items_for,
    learn_categories,
    require_payer_permission,
    suggest_category,
    suggest_store_category,
    validate_confirmation,
    view,
)

router = APIRouter(prefix="/receipts", tags=["receipts"])
logger = logging.getLogger(__name__)
OCR_FAILURE_RETRY_SECONDS = 2


def write_session(engine):
    return Session(bind=engine.execution_options(sqlite_write=True))


def recover_interrupted(engine):
    with write_session(engine) as db:
        db.execute(
            update(Receipt)
            .where(Receipt.ocr_status.in_(["pending", "processing"]))
            .values(ocr_status="failed")
        )
        db.execute(
            update(ReceiptDetailEdit)
            .where(ReceiptDetailEdit.ocr_status.in_(["pending", "processing"]))
            .values(ocr_status="failed", ocr_job=None)
        )
        db.commit()


async def process_ocr(engine, directory: Path, provider, receipt_id: int):
    try:
        deadline = monotonic() + OCR_TIMEOUT_SECONDS
        path = await run_in_threadpool(start_ocr, engine, directory, receipt_id)
        if path is None:
            return
        data = await extract_ocr(provider, path, deadline)
        await run_in_threadpool(save_ocr, engine, receipt_id, data, deadline)
    except Exception:
        # Do not include receipt text, image paths, or provider credentials in logs/API errors.
        logger.warning("Receipt OCR failed for receipt %s", receipt_id)
        await record_ocr_failure(engine, Receipt, receipt_id)


async def extract_ocr(provider, path: Path, deadline: float) -> ReceiptData:
    async with asyncio.timeout(max(0, deadline - monotonic())):
        image = await run_in_threadpool(path.read_bytes)
        return ReceiptData.model_validate(await provider.extract(image))


async def record_ocr_failure(engine, model, key, *, job: str | None = None):
    while True:
        try:
            await run_in_threadpool(fail_ocr, engine, model, key, job=job)
            return
        except OperationalError as error:
            code = getattr(error.orig, "sqlite_errorcode", 0)
            if (code & 0xFF) not in {SQLITE_BUSY, SQLITE_LOCKED}:
                raise
            # Let active requests release their transactions before trying again.
            await asyncio.sleep(OCR_FAILURE_RETRY_SECONDS)


def fail_ocr(engine, model, key, *, job: str | None = None):
    with write_session(engine) as db:
        row = db.get(model, key)
        if row is None or row.ocr_status not in {"pending", "processing"}:
            return
        if job is not None:
            if row.ocr_job != job:
                return
            row.ocr_job = None
        row.ocr_status = "failed"
        db.commit()


def start_ocr(engine, directory: Path, receipt_id: int) -> Path | None:
    with write_session(engine) as db:
        receipt = db.get(Receipt, receipt_id)
        if receipt is None or receipt.status != "draft" or receipt.ocr_status != "pending":
            return None
        receipt.ocr_status = "processing"
        path = image_path(directory, receipt.image_path)
        db.commit()
        return path


def save_ocr(engine, receipt_id: int, data: ReceiptData, deadline: float):
    with write_session(engine) as db:
        receipt = db.get(Receipt, receipt_id)
        if receipt is None or receipt.status != "draft" or receipt.ocr_status != "processing":
            return
        # OCR suggestions may target a closed month; keep as a draft for correction.
        # A retry must not replace values that the user may already have corrected.
        has_items = bool(items_for(db, receipt_id))
        preserve_layout = (
            has_items or receipt.entry_mode is not None or receipt.summary_category_id is not None
        )
        if receipt.purchase_date is None:
            receipt.purchase_date = data.date
        if not receipt.store_name:
            receipt.store_name = data.store
        if receipt.total_jpy is None:
            receipt.total_jpy = data.total_jpy
        if not preserve_layout:
            receipt.summary_label = (
                DINING_ITEM_NAME if data.detail_items is not None else SUMMARY_ITEM_NAME
            )
        if not preserve_layout and receipt.summary_category_id is None:
            receipt.summary_category_id = suggest_store_category(db, receipt.store_name)
            if data.detail_items is not None and receipt.summary_category_id is None:
                receipt.summary_category_id = db.scalar(
                    select(Category.id).where(
                        Category.name == DINING_ITEM_NAME, Category.is_active.is_(True)
                    )
                )
        detailed = [] if has_items else (
            data.detail_items if data.detail_items is not None else data.items
        )
        for index, item in enumerate(detailed, start=1):
            values = item.model_dump()
            values["category_id"] = (
                suggest_category(db, item.name, receipt.store_name) if item.kind == "product" else None
            )
            db.add(ReceiptItem(receipt_id=receipt.id, line_no=index, **values))
        receipt.ocr_status = "review"
        db.flush()
        if monotonic() >= deadline:
            raise TimeoutError
        db.commit()


@router.post("", response_model=ReceiptView, status_code=201)
def upload(
    request: Request,
    db: DB,
    user: CurrentUser,
    tasks: BackgroundTasks,
    image: Annotated[UploadFile, File()],
):
    try:
        data = image.file.read(MAX_IMAGE_BYTES + 1)
    finally:
        image.file.close()
    name = store_image(data, request.app.state.image_directory)
    try:
        receipt = Receipt(
            created_by=user.id,
            image_path=name,
            ocr_provider=request.app.state.ocr_provider.name,
            summary_label=SUMMARY_ITEM_NAME,
        )
        db.add(receipt)
        commit(db)
        result = view(db, receipt)
    except Exception:
        (request.app.state.image_directory / name).unlink(missing_ok=True)
        raise
    tasks.add_task(
        process_ocr,
        request.app.state.engine,
        request.app.state.image_directory,
        request.app.state.ocr_provider,
        receipt.id,
    )
    # Close the response's read transaction before the background writer starts.
    db.rollback()
    return result


@router.post("/manual", response_model=ReceiptView, status_code=201)
def create_manual(body: ManualReceiptCreate, db: DB, user: CurrentUser):
    if body.confirmation is not None:
        require_payer_permission(db, user, body.confirmation.payer_user_id)
    receipt = Receipt(
        created_by=user.id,
        entry_mode="summary",
        summary_label=SUMMARY_ITEM_NAME,
        ocr_status="completed",
    )
    db.add(receipt)
    db.flush()
    apply_patch(db, receipt, body.receipt)
    if body.confirmation is not None:
        validate_confirmation(db, receipt, body.confirmation.payer_user_id)
        receipt.status = "confirmed"
        learn_categories(db, receipt, user.id)
    commit(db)
    return view(db, receipt)


@router.get("", response_model=list[ReceiptView])
def history(
    db: DB,
    user: CurrentUser,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    category_id: Annotated[int | None, Query(gt=0)] = None,
    status: Literal["draft", "confirmed"] | None = None,
):
    query = select(Receipt).order_by(Receipt.purchase_date.desc(), Receipt.id.desc())
    if month:
        start, end = month_bounds(month)
        query = query.where(Receipt.purchase_date >= start, Receipt.purchase_date < end)
    if category_id is not None:
        query = query.where(
            Receipt.id.in_(
                select(ReceiptItem.receipt_id).where(
                    ReceiptItem.category_id == category_id, ReceiptItem.kind == "product"
                )
            )
        )
    if status is not None:
        query = query.where(Receipt.status == status)
    return [view(db, receipt) for receipt in db.scalars(query.limit(limit).offset(offset))]


@router.get("/{receipt_id}", response_model=ReceiptView)
def detail(receipt_id: int, db: DB, user: CurrentUser):
    return view(db, get_receipt(db, receipt_id))


@router.get("/{receipt_id}/image")
def original(receipt_id: int, request: Request, db: DB, user: CurrentUser):
    receipt = get_receipt(db, receipt_id)
    return FileResponse(
        image_path(request.app.state.image_directory, receipt.image_path),
        headers={"Cache-Control": "private, no-store"},
    )


@router.patch("/{receipt_id}", response_model=ReceiptView)
def edit(
    receipt_id: int,
    body: ReceiptPatch,
    db: DB,
    user: CurrentUser,
    expected_revision: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
):
    receipt = get_receipt(db, receipt_id)
    converting = (
        receipt.status == "confirmed"
        and receipt.entry_mode == "summary"
        and body.entry_mode == "items"
    )
    if converting and (draft := db.get(ReceiptDetailEdit, (receipt_id, user.id))):
        if draft.ocr_status in {"pending", "processing"}:
            raise HTTPException(409, "明細の読み取りが終わってから登録してください")
        expected_revision = expected_revision or draft.base_revision
    if expected_revision is not None and view(db, receipt).revision != expected_revision:
        raise HTTPException(409, "レシートが更新されています。最新情報を読み直してください")
    if "payer_user_id" in body.model_fields_set:
        require_payer_permission(db, user, body.payer_user_id, receipt)
    apply_patch(db, receipt, body)
    if receipt.status == "confirmed":
        learn_categories(db, receipt, user.id)
    if converting:
        db.execute(delete(ReceiptDetailEdit).where(ReceiptDetailEdit.receipt_id == receipt_id))
    commit(db)
    return view(db, receipt)


@router.get("/{receipt_id}/detail-edit", response_model=DetailEditView | None)
def read_detail_edit(receipt_id: int, db: DB, user: CurrentUser):
    get_receipt(db, receipt_id)
    return db.get(ReceiptDetailEdit, (receipt_id, user.id))


def store_detail_edit(db: Session, receipt_id: int, user_id: int, body: DetailDraftSave):
    receipt = get_receipt(db, receipt_id)
    if receipt.status != "confirmed" or receipt.entry_mode != "summary":
        raise HTTPException(409, "合計で確定したレシートだけ明細変更を下書きできます")
    ensure_idle(receipt)
    ensure_unlocked(db, receipt.purchase_date)
    if body.base_revision != view(db, receipt).revision:
        raise HTTPException(409, "レシートが更新されています。最新情報を読み直してください")
    row = db.get(ReceiptDetailEdit, (receipt_id, user_id))
    if row is None:
        row = ReceiptDetailEdit(
            receipt_id=receipt_id, user_id=user_id, base_revision=body.base_revision
        )
        db.add(row)
    elif row.base_revision != body.base_revision:
        raise HTTPException(409, "古い下書きを破棄してから明細変更を始めてください")
    row.draft = body.draft.model_dump()
    return receipt, row


@router.put("/{receipt_id}/detail-edit", response_model=DetailEditView)
def save_detail_edit(receipt_id: int, body: DetailDraftSave, db: DB, user: CurrentUser):
    _, row = store_detail_edit(db, receipt_id, user.id, body)
    commit(db)
    return row


@router.delete("/{receipt_id}/detail-edit", status_code=204)
def discard_detail_edit(receipt_id: int, db: DB, user: CurrentUser):
    if row := db.get(ReceiptDetailEdit, (receipt_id, user.id)):
        db.delete(row)
        commit(db)
    return Response(status_code=204)


@router.post("/{receipt_id}/detail-edit/ocr", response_model=DetailEditView, status_code=202)
def reread_details(
    receipt_id: int,
    body: DetailDraftSave,
    request: Request,
    tasks: BackgroundTasks,
    db: DB,
    user: CurrentUser,
):
    user_id = user.id
    receipt, row = store_detail_edit(db, receipt_id, user_id, body)
    if row.ocr_status not in {"pending", "processing"}:
        directory = request.app.state.image_directory
        path = image_path(directory, receipt.image_path)
        job = uuid4().hex
        row.ocr_job = job
        row.ocr_status = "pending"
        row.candidates = []
        tasks.add_task(
            process_detail_ocr, request.app.state.engine, request.app.state.ocr_provider,
            (receipt_id, user_id), job, path, receipt.store_name,
        )
    commit(db)
    result = DetailEditView.model_validate(row)
    db.rollback()
    return result


async def process_detail_ocr(engine, provider, key, job: str, path: Path, store_name: str | None):
    try:
        deadline = monotonic() + OCR_TIMEOUT_SECONDS
        if not await run_in_threadpool(start_detail_ocr, engine, key, job):
            return
        data = await extract_ocr(provider, path, deadline)
        await run_in_threadpool(save_detail_ocr, engine, key, job, store_name, data, deadline)
    except Exception:
        logger.warning("Detail OCR failed for receipt %s", key[0])
        await record_ocr_failure(engine, ReceiptDetailEdit, key, job=job)


def start_detail_ocr(engine, key, job: str) -> bool:
    with write_session(engine) as db:
        row = db.get(ReceiptDetailEdit, key)
        if row is None or row.ocr_job != job or row.ocr_status != "pending":
            return False
        row.ocr_status = "processing"
        db.commit()
        return True


def save_detail_ocr(engine, key, job: str, store_name: str | None, data: ReceiptData, deadline: float):
    items = data.detail_items if data.detail_items is not None else data.items
    with write_session(engine) as db:
        row = db.get(ReceiptDetailEdit, key)
        if row is None or row.ocr_job != job or row.ocr_status != "processing":
            return
        row.candidates = [
            item.model_dump() | {"category_id": suggest_category(db, item.name, store_name)}
            if item.kind == "product" else item.model_dump()
            for item in items
        ]
        row.ocr_status = "review" if items else "failed"
        row.ocr_job = None
        db.flush()
        if monotonic() >= deadline:
            raise TimeoutError
        db.commit()


@router.post("/{receipt_id}/confirm", response_model=ReceiptView)
def confirm(receipt_id: int, body: Confirmation, db: DB, user: CurrentUser):
    receipt = get_receipt(db, receipt_id)
    if receipt.status == "confirmed":
        raise HTTPException(409, "このレシートは確定済みです")
    require_payer_permission(db, user, body.payer_user_id)
    validate_confirmation(db, receipt, body.payer_user_id)
    receipt.status = "confirmed"
    learn_categories(db, receipt, user.id)
    commit(db)
    return view(db, receipt)


@router.post("/{receipt_id}/ocr/retry", status_code=202)
def retry(
    receipt_id: int,
    request: Request,
    db: DB,
    user: CurrentUser,
    tasks: BackgroundTasks,
    expected_revision: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
):
    receipt = get_receipt(db, receipt_id)
    if receipt.status != "draft":
        raise HTTPException(409, "未確定のレシートだけ再試行できます")
    ensure_idle(receipt)
    if expected_revision is not None and view(db, receipt).revision != expected_revision:
        raise HTTPException(409, "レシートが更新されています。最新情報を読み直してください")
    image_path(request.app.state.image_directory, receipt.image_path)
    db.execute(delete(ReceiptItem).where(ReceiptItem.receipt_id == receipt_id))
    receipt.purchase_date = None
    receipt.store_name = None
    receipt.total_jpy = None
    receipt.entry_mode = None
    receipt.summary_label = SUMMARY_ITEM_NAME
    receipt.summary_category_id = None
    receipt.detail_candidates = None
    receipt.ocr_status = "pending"
    receipt.ocr_provider = request.app.state.ocr_provider.name
    commit(db)
    tasks.add_task(
        process_ocr,
        request.app.state.engine,
        request.app.state.image_directory,
        request.app.state.ocr_provider,
        receipt_id,
    )
    return {"ocr_status": "pending"}


@router.delete("/{receipt_id}", status_code=204)
def remove(
    receipt_id: int,
    request: Request,
    db: DB,
    user: CurrentUser,
    expected_revision: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
):
    receipt = get_receipt(db, receipt_id)
    ensure_idle(receipt)
    ensure_unlocked(db, receipt.purchase_date)
    if expected_revision is not None and view(db, receipt).revision != expected_revision:
        raise HTTPException(409, "レシートが更新されています。最新情報を読み直してください")
    path = (
        image_path(request.app.state.image_directory, receipt.image_path)
        if receipt.image_path
        else None
    )
    db.delete(receipt)
    commit(db)
    if path:
        path.unlink(missing_ok=True)
    return Response(status_code=204)
