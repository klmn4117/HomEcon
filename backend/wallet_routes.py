from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from backend import wallets
from backend.api import DB, Admin, CurrentUser, commit

router = APIRouter(prefix="/settings", tags=["wallet"])


class WalletChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["single", "multiple"]
    effective_from: str | None = None


class ScheduledChange(BaseModel):
    effective_from: str
    mode: Literal["single", "multiple"]


class WalletSettings(BaseModel):
    current_month: str
    current_mode: Literal["single", "multiple"]
    next_month: str
    next_mode: Literal["single", "multiple"]
    changes: list[ScheduledChange]


def settings_view(db):
    current, upcoming = wallets.current_month(), wallets.next_month()
    return WalletSettings(
        current_month=current,
        current_mode=wallets.wallet_mode(db, current),
        next_month=upcoming,
        next_mode=wallets.wallet_mode(db, upcoming),
        changes=wallets.changes(db),
    )


@router.get("/wallet", response_model=WalletSettings)
def read_settings(db: DB, user: CurrentUser):
    return settings_view(db)


@router.patch("/wallet", response_model=WalletSettings)
def update_settings(body: WalletChange, db: DB, admin: Admin):
    wallets.save_schedule(db, body.effective_from or wallets.next_month(), body.mode)
    commit(db)
    return settings_view(db)
