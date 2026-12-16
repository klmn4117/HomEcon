from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Setting, SettlementMember, SettlementMonth, User
from backend.months import month_bounds


def current_month() -> str:
    return datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m")


def next_month() -> str:
    _, start = month_bounds(current_month())
    return start.isoformat()[:7]


def changes(db: Session) -> list[dict]:
    setting = db.get(Setting, "wallet_schedule")
    return setting.value_json["changes"] if setting else []


def scheduled_mode(schedule: list[dict], month: str) -> str:
    mode = "single"
    for change in sorted(schedule, key=lambda entry: entry["effective_from"]):
        if change["effective_from"] <= month:
            mode = change["mode"]
    return mode


def wallet_mode(db: Session, month: str) -> str:
    month_bounds(month)
    snapshot = db.get(SettlementMonth, month)
    return snapshot.wallet_mode if snapshot else scheduled_mode(changes(db), month)


def ensure_month(db: Session, month: str) -> SettlementMonth:
    snapshot = db.get(SettlementMonth, month)
    if snapshot is None:
        snapshot = SettlementMonth(month=month, wallet_mode=wallet_mode(db, month))
        db.add(snapshot)
        db.flush()
    if snapshot.wallet_mode == "multiple" and not db.scalar(
        select(SettlementMember.user_id).where(SettlementMember.month == month).limit(1)
    ):
        users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).all()
        db.add_all(
            [SettlementMember(month=month, user_id=user.id, weight=Decimal(1)) for user in users]
        )
        db.flush()
    return snapshot


def save_schedule(db: Session, month: str, mode: str):
    month_bounds(month)
    if month < next_month():
        raise HTTPException(422, "財布の切替は翌月以降を指定してください")
    schedule = [entry for entry in changes(db) if entry["effective_from"] != month]
    schedule.append({"effective_from": month, "mode": mode})
    schedule.sort(key=lambda entry: entry["effective_from"])
    # A future-dated receipt may already have frozen its month's mode.
    for snapshot in db.scalars(select(SettlementMonth).where(SettlementMonth.month >= month)):
        if snapshot.wallet_mode != scheduled_mode(schedule, snapshot.month):
            raise HTTPException(409, f"{snapshot.month}の財布モードは保存済みのため変更できません")
    setting = db.get(Setting, "wallet_schedule")
    if setting is None:
        db.add(Setting(key="wallet_schedule", value_json={"changes": schedule}))
    else:
        setting.value_json = {"changes": schedule}
