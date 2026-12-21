from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, select

from backend.api import DB, Admin, CurrentUser, commit
from backend.models import SettlementMember, SettlementMonth, SettlementTransfer, User
from backend.months import month_bounds
from backend.settlement_service import apply_transfers, monthly_state, payment_rows
from backend.wallets import ensure_month

router = APIRouter(tags=["settlements"])
Token = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemberInput(Input):
    user_id: int = Field(strict=True, gt=0)
    weight: Decimal = Field(ge=0, le=1000000, max_digits=13, decimal_places=6)


class MembersChange(Input):
    members: list[MemberInput] = Field(min_length=1, max_length=50)
    calculation_token: Token

    @model_validator(mode="after")
    def validate_members(self):
        if len({row.user_id for row in self.members}) != len(self.members):
            raise ValueError("参加者は重複できません")
        if not any(row.weight > 0 for row in self.members):
            raise ValueError("負担割合が1以上の参加者を1人以上指定してください")
        return self


class MonthInput(Input):
    month: str


class ConfirmMonth(MonthInput):
    calculation_token: Token


class TransferInput(MonthInput):
    from_user_id: int = Field(strict=True, gt=0)
    to_user_id: int = Field(strict=True, gt=0)
    amount_jpy: int = Field(strict=True, gt=0, le=10**12)
    transferred_at: datetime

    @field_validator("transferred_at")
    @classmethod
    def actual_time(cls, value):
        if value.tzinfo is None:
            raise ValueError("送金日時にはタイムゾーンを指定してください")
        value = value.astimezone(UTC).replace(tzinfo=None)
        if value > datetime.now(UTC).replace(tzinfo=None):
            raise ValueError("送金日時に未来の日時は指定できません")
        return value


def require_fresh(state, token):
    if state["calculation_token"] != token:
        raise HTTPException(409, "精算の内容が更新されました。再読み込みして確認してください")


@router.get("/settlements/monthly")
def read_month(db: DB, user: CurrentUser, month: Annotated[str, Query()]):
    return monthly_state(db, month)


@router.put("/settlements/{month}/members")
def update_members(month: str, body: MembersChange, db: DB, admin: Admin):
    state = monthly_state(db, month)
    require_fresh(state, body.calculation_token)
    if state["wallet_mode"] != "multiple" or state["status"] == "confirmed":
        raise HTTPException(409, "別財布の未確定月だけ参加者・負担割合を変更できます")
    existing = {row["user_id"] for row in state["members"]}
    selected = {row.user_id for row in body.members}
    required = {
        row.payer_id
        for row in payment_rows(db, month)
        if row.payer_id is not None and row.eligible_jpy > 0
    }
    for transfer in db.scalars(select(SettlementTransfer).where(SettlementTransfer.month == month)):
        required.update([transfer.from_user_id, transfer.to_user_id])
    if not required <= selected:
        raise HTTPException(422, "支払・送金記録がある参加者は除外できません")
    for member in body.members:
        person = db.get(User, member.user_id)
        if person is None or (not person.is_active and member.user_id not in existing):
            raise HTTPException(422, "有効なユーザーを指定してください")
    ensure_month(db, month)
    db.execute(delete(SettlementMember).where(SettlementMember.month == month))
    db.add_all(
        [
            SettlementMember(month=month, user_id=row.user_id, weight=row.weight)
            for row in body.members
        ]
    )
    commit(db)
    return monthly_state(db, month)


@router.post("/settlements/confirm")
def confirm_month(body: ConfirmMonth, db: DB, admin: Admin):
    state = monthly_state(db, body.month)
    require_fresh(state, body.calculation_token)
    if not state["can_confirm"]:
        raise HTTPException(409, " / ".join(state["confirmation_blockers"]))
    snapshot = ensure_month(db, body.month)
    for member in state["members"]:
        row = db.get(SettlementMember, (body.month, member["user_id"]))
        if row is None:
            row = SettlementMember(month=body.month, user_id=member["user_id"])
            db.add(row)
        row.weight = Decimal(member["weight"])
        row.paid_jpy, row.owed_jpy, row.net_jpy = (
            member["paid_jpy"],
            member["owed_jpy"],
            member["net_jpy"],
        )
    snapshot.status, snapshot.confirmed_by = "confirmed", admin.id
    snapshot.confirmed_at = datetime.now(UTC).replace(tzinfo=None)
    commit(db)
    return monthly_state(db, body.month)


@router.post("/settlements/unlock")
def unlock(body: MonthInput, db: DB, admin: Admin):
    month_bounds(body.month)
    row = db.get(SettlementMonth, body.month)
    if row is None or row.status != "confirmed":
        raise HTTPException(409, "確定済みの月だけ解除できます")
    row.status, row.confirmed_at, row.confirmed_by = "unconfirmed", None, None
    commit(db)
    return monthly_state(db, body.month)


def locked_state(db, month):
    state = monthly_state(db, month)
    if state["wallet_mode"] != "multiple" or state["status"] != "confirmed" or state["issues"]:
        raise HTTPException(409, "整合性を確認した精算確定済み月だけ送金を記録・確認できます")
    return state


@router.post("/settlement-transfers", status_code=201)
def record_transfer(body: TransferInput, db: DB, user: CurrentUser):
    state = locked_state(db, body.month)
    if not user.is_admin and user.id != body.from_user_id:
        raise HTTPException(403, "自分の支払いだけ記録できます")
    if body.from_user_id == body.to_user_id:
        raise HTTPException(422, "送金元と送金先は別の参加者を指定してください")
    candidate = SettlementTransfer(**body.model_dump(exclude={"month"}), month=body.month)
    transfers = list(
        db.scalars(
            select(SettlementTransfer)
            .where(SettlementTransfer.month == body.month)
            .order_by(SettlementTransfer.id)
        )
    )
    _, issues = apply_transfers(
        {row["user_id"]: row["net_jpy"] for row in state["members"]}, [*transfers, candidate]
    )
    if issues:
        raise HTTPException(
            422, "未確認分を含む未精算額を超えています。送金元・先・金額を確認してください"
        )
    db.add(candidate)
    commit(db)
    return monthly_state(db, body.month)


@router.post("/settlement-transfers/{transfer_id}/confirm")
def confirm_transfer(transfer_id: int, db: DB, user: CurrentUser):
    row = db.get(SettlementTransfer, transfer_id)
    if row is None:
        raise HTTPException(404, "送金記録が見つかりません")
    if not user.is_admin and user.id != row.to_user_id:
        raise HTTPException(403, "受取人または管理者が確認してください")
    locked_state(db, row.month)
    if row.status != "pending":
        raise HTTPException(409, "この送金は確認済みです")
    row.status, row.confirmed_at = "confirmed", datetime.now(UTC).replace(tzinfo=None)
    month = row.month
    commit(db)
    return monthly_state(db, month)


@router.delete("/settlement-transfers/{transfer_id}", status_code=204)
def withdraw_transfer(transfer_id: int, db: DB, user: CurrentUser):
    row = db.get(SettlementTransfer, transfer_id)
    if row is None:
        raise HTTPException(404, "送金記録が見つかりません")
    if not user.is_admin and user.id != row.from_user_id:
        raise HTTPException(403, "支払者または管理者が取り消してください")
    if row.status != "pending":
        raise HTTPException(409, "確認済みの送金は取り消せません")
    db.delete(row)
    commit(db)
    return Response(status_code=204)
