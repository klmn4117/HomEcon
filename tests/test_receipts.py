import asyncio
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from sqlite3 import SQLITE_BUSY, OperationalError as SQLiteOperationalError
from threading import Event

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend import receipt_routes
from backend.models import Category, CategoryRule, Receipt, ReceiptPayment, SettlementMonth
from backend.ocr import ReceiptData, parse_lines
from backend.receipt_routes import recover_interrupted
from backend.receipt_schemas import ItemInput


class FakeOCR:
    name = "test"
    fail = False

    async def extract(self, image):
        if self.fail:
            raise RuntimeError("test failure")
        return ReceiptData(
            store="スーパー",
            date=date(2026, 11, 30),
            total_jpy=250,
            items=[
                ItemInput(name="牛乳", amount_jpy=300),
                ItemInput(name="値引", amount_jpy=-50, kind="adjustment"),
            ],
        )


@pytest.fixture
def receipt_client(app, tmp_path):
    app.state.image_directory = tmp_path / "images"
    app.state.ocr_provider = FakeOCR()
    with TestClient(app) as client:
        response = client.post(
            "/auth/login", json={"username": "admin", "password": "test-password-123"}
        )
        client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
        yield client


def image_bytes():
    output = io.BytesIO()
    Image.new("RGB", (64, 128), "white").save(output, format="PNG")
    return output.getvalue()


def upload(client):
    response = client.post(
        "/receipts", files={"image": ("../../receipt.png", image_bytes(), "image/png")}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_ocr_timeout_allows_retry(receipt_client, app, monkeypatch):
    async def stalled_extract(image):
        await asyncio.Event().wait()

    provider = app.state.ocr_provider
    with monkeypatch.context() as patch:
        patch.setattr(receipt_routes, "OCR_TIMEOUT_SECONDS", 0.1)
        patch.setattr(provider, "extract", stalled_extract)
        receipt_id = upload(receipt_client)

    path = f"/receipts/{receipt_id}"
    timed_out = receipt_client.get(path).json()
    assert timed_out["ocr_status"] == "failed"
    assert timed_out["items"] == []
    assert receipt_client.get(f"{path}/image").status_code == 200
    assert receipt_client.post(f"{path}/ocr/retry").status_code == 202
    assert receipt_client.get(path).json()["ocr_status"] == "review"


def test_ocr_failure_state_is_retried_after_sqlite_lock(receipt_client, monkeypatch):
    write_session = receipt_routes.write_session
    attempts = 0

    def temporarily_locked(engine):
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            error = SQLiteOperationalError("database is locked")
            error.sqlite_errorcode = SQLITE_BUSY
            raise OperationalError("BEGIN IMMEDIATE", None, error)
        return write_session(engine)

    monkeypatch.setattr(receipt_routes, "write_session", temporarily_locked)
    monkeypatch.setattr(receipt_routes, "OCR_FAILURE_RETRY_SECONDS", 0)
    receipt_id = upload(receipt_client)

    assert attempts == 3
    assert receipt_client.get(f"/receipts/{receipt_id}").json()["ocr_status"] == "failed"


def test_detail_ocr_timeout_keeps_manual_draft(receipt_client, app, monkeypatch):
    receipt_id = upload(receipt_client)
    path = f"/receipts/{receipt_id}"
    summary = {"entry_mode": "summary", "summary_category_id": 2}
    assert receipt_client.patch(path, json=summary).is_success
    assert receipt_client.post(f"{path}/confirm", json={}).is_success
    original = receipt_client.get(path).json()
    draft = {
        "purchase_date": original["purchase_date"],
        "store_name": "手入力した店名",
        "total_jpy": "250",
        "payer_user_id": "",
        "items": [],
    }

    async def stalled_extract(image):
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(receipt_routes, "OCR_TIMEOUT_SECONDS", 0.1)
        patch.setattr(app.state.ocr_provider, "extract", stalled_extract)
        response = receipt_client.post(
            f"{path}/detail-edit/ocr",
            json={"base_revision": original["revision"], "draft": draft},
        )
    assert response.status_code == 202
    edit = receipt_client.get(f"{path}/detail-edit").json()
    assert edit["ocr_status"] == "failed"
    assert edit["draft"] == draft
    assert edit["candidates"] == []
    assert receipt_client.get(path).json() == original


def classify(client, receipt_id):
    data = client.get(f"/receipts/{receipt_id}").json()
    return client.patch(
        f"/receipts/{receipt_id}",
        json={
            "items": [
                {
                    "name": item["name"],
                    "amount_jpy": item["amount_jpy"],
                    "kind": item["kind"],
                    "category_id": 1 if item["kind"] == "product" else None,
                }
                for item in data["items"]
            ]
        },
    )


def test_upload_review_confirm_learn_and_original(receipt_client, app):
    client = receipt_client
    rid = upload(client)
    data = client.get(f"/receipts/{rid}").json()
    assert data["status"] == "draft" and data["ocr_status"] == "review"
    assert data["difference_jpy"] == 0
    assert data["items"][0]["category_id"] is None
    assert "image_path" not in data
    with Session(app.state.engine) as db:
        assert db.scalar(select(func.count()).select_from(CategoryRule)) == 0
    assert client.get(f"/receipts/{rid}/image").content == image_bytes()
    assert client.post(f"/receipts/{rid}/confirm", json={}).status_code == 422
    assert classify(client, rid).status_code == 200
    response = client.post(f"/receipts/{rid}/confirm", json={})
    assert response.status_code == 200 and response.json()["status"] == "confirmed"
    assert client.post(f"/receipts/{rid}/confirm", json={}).status_code == 409
    with Session(app.state.engine) as db:
        assert db.get(ReceiptPayment, rid) is None
        assert db.scalar(select(func.count()).select_from(CategoryRule)) == 1
    second = upload(client)
    assert client.get(f"/receipts/{second}").json()["items"][0]["category_id"] == 1
    assert len(client.get("/receipts?month=2026-11").json()) == 2
    assert client.get("/receipts?month=2026-12").json() == []


@pytest.mark.parametrize(
    "patch",
    [
        {"total_jpy": 249},
        {"purchase_date": None},
        {"store_name": None},
        {"items": []},
        {"items": [{"name": "牛乳", "amount_jpy": 250}]},
    ],
)
def test_confirmed_invalid_edit_rolls_back(receipt_client, patch):
    client = receipt_client
    rid = upload(client)
    classify(client, rid)
    assert client.post(f"/receipts/{rid}/confirm", json={}).status_code == 200
    original = client.get(f"/receipts/{rid}").json()
    assert client.patch(f"/receipts/{rid}", json=patch).status_code == 422
    assert client.get(f"/receipts/{rid}").json() == original


def test_multiple_wallet_payment_atomic_update(receipt_client, app):
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2026-11", wallet_mode="multiple"))
        db.commit()
    client = receipt_client
    rid = upload(client)
    classify(client, rid)
    assert client.post(f"/receipts/{rid}/confirm", json={}).status_code == 422
    assert client.post(f"/receipts/{rid}/confirm", json={"payer_user_id": 999}).status_code == 422
    assert client.post(f"/receipts/{rid}/confirm", json={"payer_user_id": 1}).status_code == 200
    response = client.patch(
        f"/receipts/{rid}",
        json={"total_jpy": 400, "items": [{"name": "牛乳", "amount_jpy": 400, "category_id": 1}]},
    )
    assert response.status_code == 200, response.text
    with Session(app.state.engine) as db:
        payment = db.get(ReceiptPayment, rid)
        assert payment.amount_jpy == 400 and payment.payer_user_id == 1
    assert client.patch(f"/receipts/{rid}", json={"total_jpy": 399}).status_code == 422
    with Session(app.state.engine) as db:
        assert db.get(ReceiptPayment, rid).amount_jpy == 400
    assert client.patch(f"/receipts/{rid}", json={"payer_user_id": 2}).status_code == 200
    with Session(app.state.engine) as db:
        assert db.get(ReceiptPayment, rid).payer_user_id == 2


def test_closed_month_prevents_edit_delete_and_move(receipt_client, app):
    client = receipt_client
    rid = upload(client)
    classify(client, rid)
    assert client.post(f"/receipts/{rid}/confirm", json={}).status_code == 200
    with Session(app.state.engine) as db:
        month = db.get(SettlementMonth, "2026-11")
        month.wallet_mode, month.status = "multiple", "confirmed"
        month.confirmed_by, month.confirmed_at = 1, datetime(2026, 12, 1)
        db.commit()
    assert client.patch(f"/receipts/{rid}", json={"purchase_date": "2026-12-01"}).status_code == 409
    assert client.delete(f"/receipts/{rid}").status_code == 409
    other = upload(client)
    assert client.post(f"/receipts/{other}/confirm", json={}).status_code == 409
    # An OCR draft never contributed to the closed month; a wrong date can be fixed.
    assert (
        client.patch(f"/receipts/{other}", json={"purchase_date": "2026-12-01"}).status_code == 200
    )


def test_move_into_closed_month_rejected(receipt_client, app):
    client = receipt_client
    rid = upload(client)
    with Session(app.state.engine) as db:
        db.add(
            SettlementMonth(
                month="2026-12",
                wallet_mode="multiple",
                status="confirmed",
                confirmed_by=1,
                confirmed_at=datetime(2027, 1, 1),
            )
        )
        db.commit()
    assert client.patch(f"/receipts/{rid}", json={"purchase_date": "2026-12-01"}).status_code == 409


def test_failed_ocr_retry_and_manual_completion(receipt_client, app):
    client = receipt_client
    app.state.ocr_provider.fail = True
    rid = upload(client)
    assert client.get(f"/receipts/{rid}").json()["ocr_status"] == "failed"
    app.state.ocr_provider.fail = False
    assert client.post(f"/receipts/{rid}/ocr/retry").status_code == 202
    assert client.get(f"/receipts/{rid}").json()["ocr_status"] == "review"
    assert client.post(f"/receipts/{rid}/ocr/retry").status_code == 409
    app.state.ocr_provider.fail = True
    manual = upload(client)
    response = client.patch(
        f"/receipts/{manual}",
        json={
            "purchase_date": "2026-11-30",
            "store_name": "手入力",
            "total_jpy": 100,
            "items": [{"name": "パン", "amount_jpy": 100, "category_id": 1}],
        },
    )
    assert response.status_code == 200
    assert client.post(f"/receipts/{manual}/ocr/retry").status_code == 409
    assert client.post(f"/receipts/{manual}/confirm", json={}).status_code == 200


def test_delete_cascades_and_deletes_image(receipt_client, app):
    rid = upload(receipt_client)
    assert len(list(app.state.image_directory.iterdir())) == 1
    assert receipt_client.delete(f"/receipts/{rid}").status_code == 204
    assert receipt_client.get(f"/receipts/{rid}").status_code == 404
    assert list(app.state.image_directory.iterdir()) == []


@pytest.mark.parametrize(
    "body",
    [
        {"total_jpy": 1.5},
        {"total_jpy": True},
        {"total_jpy": -1},
        {"status": "confirmed"},
        {"items": None},
        {"items": [{"name": "パン", "amount_jpy": 1, "category_id": 999}]},
        {"items": [{"name": "パン", "amount_jpy": -1}]},
        {"items": [{"name": "調整", "amount_jpy": -1, "kind": "adjustment", "category_id": 1}]},
    ],
)
def test_invalid_receipt_input(receipt_client, body):
    rid = upload(receipt_client)
    assert receipt_client.patch(f"/receipts/{rid}", json=body).status_code == 422


def test_upload_validation_and_auth(receipt_client, app):
    client = receipt_client
    assert (
        client.post(
            "/receipts", files={"image": ("bad.png", b"not a picture", "image/png")}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/receipts", files={"image": ("big.png", b"x" * (10 * 1024 * 1024 + 1))}
        ).status_code
        == 413
    )
    assert not app.state.image_directory.exists()
    client.headers.pop("Authorization")
    assert client.get("/receipts").status_code == 401
    assert client.post("/receipts", files={"image": ("ok.png", image_bytes())}).status_code == 401
    assert client.get("/receipts/1/image").status_code == 401


def test_streamed_oversized_upload_is_rejected_before_spooling(receipt_client):
    def chunks():
        yield (
            b"--boundary\r\nContent-Disposition: form-data; "
            + b'name="image"; filename="r.png"\r\n\r\n'
        )
        for _ in range(12):
            yield b"x" * 1024 * 1024
        yield b"\r\n--boundary--\r\n"

    response = receipt_client.post(
        "/receipts",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=boundary"},
    )
    assert response.status_code == 413


def test_rule_corrections_do_not_change_historical_receipts(receipt_client):
    client = receipt_client
    first = upload(client)
    classify(client, first)
    assert client.post(f"/receipts/{first}/confirm", json={}).status_code == 200
    second = upload(client)
    assert client.post(f"/receipts/{second}/confirm", json={}).status_code == 200
    assert (
        client.patch(
            f"/receipts/{second}",
            json={
                "items": [
                    {"name": "牛乳", "amount_jpy": 300, "category_id": 2},
                    {"name": "値引", "amount_jpy": -50, "kind": "adjustment"},
                ]
            },
        ).status_code
        == 200
    )
    assert client.get(f"/receipts/{first}").json()["items"][0]["category_id"] == 1
    third = upload(client)
    assert client.get(f"/receipts/{third}").json()["items"][0]["category_id"] == 2


def test_recover_interrupted_and_processing_blocks_mutation(receipt_client, app):
    rid = upload(receipt_client)
    with Session(app.state.engine) as db:
        db.get(Receipt, rid).ocr_status = "processing"
        db.commit()
    assert receipt_client.patch(f"/receipts/{rid}", json={"total_jpy": 250}).status_code == 409
    assert receipt_client.post(f"/receipts/{rid}/confirm", json={}).status_code == 409
    assert receipt_client.delete(f"/receipts/{rid}").status_code == 409
    recover_interrupted(app.state.engine)
    assert receipt_client.get(f"/receipts/{rid}").json()["ocr_status"] == "failed"


def test_delete_revision_protects_updates_and_removes_confirmed_payment(receipt_client, app):
    client = receipt_client
    with Session(app.state.engine) as db:
        db.add(SettlementMonth(month="2026-11", wallet_mode="multiple"))
        db.commit()
    rid = upload(client)
    classify(client, rid)
    assert client.post(f"/receipts/{rid}/confirm", json={"payer_user_id": 2}).status_code == 200
    previous = client.get(f"/receipts/{rid}").json()
    assert client.patch(f"/receipts/{rid}", json={"store_name": "別画面で訂正"}).status_code == 200
    assert (
        client.delete(
            f"/receipts/{rid}", params={"expected_revision": previous["revision"]}
        ).status_code
        == 409
    )
    assert client.get(f"/receipts/{rid}/image").status_code == 200
    current = client.get(f"/receipts/{rid}").json()
    with Session(app.state.engine) as db:
        learned_count = db.scalar(select(func.count()).select_from(CategoryRule))
    assert (
        client.delete(
            f"/receipts/{rid}", params={"expected_revision": current["revision"]}
        ).status_code
        == 204
    )
    assert client.get("/reports/monthly?month=2026-11").json()["total_jpy"] == 0
    assert client.get("/settlements/monthly?month=2026-11").json()["total_jpy"] == 0
    assert client.get(f"/receipts/{rid}/image").status_code == 404
    with Session(app.state.engine) as db:
        assert db.get(ReceiptPayment, rid) is None
        assert db.scalar(select(func.count()).select_from(CategoryRule)) == learned_count


def test_delete_rechecks_settlement_lock_after_confirmation_screen(receipt_client, app):
    rid = upload(receipt_client)
    original = receipt_client.get(f"/receipts/{rid}").json()
    with Session(app.state.engine) as db:
        db.add(
            SettlementMonth(
                month="2026-11",
                wallet_mode="multiple",
                status="confirmed",
                confirmed_at=datetime(2026, 11, 30),
                confirmed_by=1,
            )
        )
        db.commit()
    response = receipt_client.delete(
        f"/receipts/{rid}", params={"expected_revision": original["revision"]}
    )
    assert response.status_code == 409
    assert receipt_client.get(f"/receipts/{rid}").status_code == 200
    assert receipt_client.get(f"/receipts/{rid}/image").status_code == 200


def test_delete_rejects_processing_invalid_revision_and_unauthenticated_user(receipt_client, app):
    rid = upload(receipt_client)
    assert (
        receipt_client.delete(
            f"/receipts/{rid}", params={"expected_revision": "invalid"}
        ).status_code
        == 422
    )
    with Session(app.state.engine) as db:
        db.get(Receipt, rid).ocr_status = "processing"
        db.commit()
    assert receipt_client.delete(f"/receipts/{rid}").status_code == 409
    receipt_client.headers.pop("Authorization")
    assert receipt_client.delete(f"/receipts/{rid}").status_code == 401


def test_dining_ocr_creates_draft_with_one_categorized_item(receipt_client, app):
    class DiningOCR:
        name = "dining-test"

        async def extract(self, image):
            return parse_lines(["レストラン", "2026/11/30", "料理 ¥880", "合計 ¥1,100"])

    app.state.ocr_provider = DiningOCR()
    with Session(app.state.engine) as db:
        category = Category(name="外食", sort_order=10)
        db.add(category)
        db.commit()
        category_id = category.id

    receipt_id = upload(receipt_client)
    data = receipt_client.get(f"/receipts/{receipt_id}").json()
    assert data["status"] == "draft" and data["ocr_status"] == "review"
    assert data["summary_label"] == "外食"
    assert data["summary_category_id"] == category_id
    assert [(item["name"], item["amount_jpy"]) for item in data["items"]] == [("料理", 880)]

    draft = receipt_client.patch(
        f"/receipts/{receipt_id}",
        json={"entry_mode": "summary", "summary_category_id": category_id},
    ).json()
    assert draft["items"][0]["name"] == "料理"
    result = receipt_client.post(f"/receipts/{receipt_id}/confirm", json={})
    assert result.status_code == 200, result.text
    confirmed = result.json()
    assert confirmed["difference_jpy"] == 0
    assert [
        (item["name"], item["amount_jpy"], item["category_id"]) for item in confirmed["items"]
    ] == [("外食", 1100, category_id)]
    assert [(item["name"], item["amount_jpy"]) for item in confirmed["detail_candidates"]] == [
        ("料理", 880)
    ]


def test_converts_existing_summary_after_rereading(receipt_client, app):
    client = receipt_client
    rid = upload(client)
    path = f"/receipts/{rid}"
    assert client.patch(path, json={"entry_mode": "summary", "summary_category_id": 2}).is_success
    assert client.post(path + "/confirm", json={}).is_success

    # Simulate a summary saved before the application retained detail candidates.
    with Session(app.state.engine) as db:
        db.get(Receipt, rid).detail_candidates = None
        db.commit()

    original = client.get(path).json()
    draft_path = path + "/detail-edit"
    edit = {
        "base_revision": original["revision"],
        "draft": {
            "purchase_date": original["purchase_date"], "store_name": original["store_name"],
            "total_jpy": "250", "payer_user_id": "", "items": [],
        },
    }
    started, release = Event(), Event()

    class BlockingOCR(FakeOCR):
        async def extract(self, image):
            started.set()
            assert await asyncio.to_thread(release.wait, 8)
            return await super().extract(image)

    app.state.ocr_provider = BlockingOCR()
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(client.post, draft_path + "/ocr", json=edit)
        try:
            assert started.wait(5)
            assert client.get(draft_path).json()["ocr_status"] == "processing"
            edit["draft"]["items"] = [
                {"name": "手入力中", "amount_jpy": "", "kind": "product", "category_id": ""}
            ]
            assert client.put(draft_path, json=edit).is_success
            assert client.patch(path, json={"entry_mode": "items", "items": []}).status_code == 409
            assert client.get(path).json() == original
        finally:
            release.set()
        reread = job.result()
    assert reread.status_code == 202 and reread.json()["ocr_status"] == "pending"
    assert client.get(path).json() == original
    edit_result = client.get(draft_path).json()
    assert edit_result["ocr_status"] == "review" and edit_result["draft"] == edit["draft"]
    detail = edit_result["candidates"]
    assert [(item["name"], item["amount_jpy"]) for item in detail] == [("牛乳", 300), ("値引", -50)]
    detail[0]["category_id"] = 1
    revision = {"expected_revision": original["revision"]}
    payload = {"entry_mode": "items", "items": detail}
    incomplete = {"entry_mode": "items", "items": detail[:1]}
    assert client.patch(path, params=revision, json=incomplete).status_code == 422
    assert client.get(path).json() == original
    result = client.patch(path, params=revision, json=payload)
    assert result.is_success
    updated = result.json()
    assert updated["status"] == "confirmed" and updated["entry_mode"] == "items"
    assert updated["total_jpy"] == 250 and updated["difference_jpy"] == 0
    assert [item["name"] for item in updated["items"]] == ["牛乳", "値引"]
    assert client.patch(path, params=revision, json=payload).status_code == 409
    assert client.get(draft_path).json() is None
    assert client.get(path + "/image").content == image_bytes()


def test_learns_the_store_category_only_from_summary_mode(receipt_client):
    receipt_id = upload(receipt_client)
    path = f"/receipts/{receipt_id}"
    assert (
        receipt_client.patch(
            path, json={"entry_mode": "summary", "summary_category_id": 2}
        ).status_code
        == 200
    )
    pending = receipt_client.get(path).json()
    assert [row["name"] for row in pending["items"]] == ["牛乳", "値引"]
    assert receipt_client.post(path + "/confirm", json={}).status_code == 200

    next_id = upload(receipt_client)
    next_path = f"/receipts/{next_id}"
    assert receipt_client.get(next_path).json()["summary_category_id"] == 2
    assert (
        receipt_client.patch(
            next_path, json={"entry_mode": "items", "summary_category_id": 1}
        ).status_code
        == 422
    )
    assert receipt_client.patch(next_path, json={"entry_mode": "items"}).status_code == 200
    assert classify(receipt_client, next_id).status_code == 200
    assert receipt_client.post(next_path + "/confirm", json={}).status_code == 200

    final_id = upload(receipt_client)
    data = receipt_client.get(f"/receipts/{final_id}").json()
    assert data["summary_category_id"] == 2
    assert data["items"][0]["category_id"] == 1
