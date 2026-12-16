import hashlib
import json
from dataclasses import asdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend import wallets
from backend.models import (
    Receipt,
    ReceiptPayment,
    SettlementMember,
    SettlementMonth,
    SettlementTransfer,
    User,
)
from backend.months import month_bounds
from backend.settlement import allocate


def payment_rows(db: Session, month: str):
    start, end = month_bounds(month)
    return db.execute(
        select(
            Receipt.id, Receipt.total_jpy, ReceiptPayment.payer_user_id, ReceiptPayment.amount_jpy
        )
        .outerjoin(ReceiptPayment, ReceiptPayment.receipt_id == Receipt.id)
        .where(
            Receipt.status == "confirmed",
            Receipt.purchase_date >= start,
            Receipt.purchase_date < end,
        )
        .order_by(Receipt.id)
    ).all()


def member_weights(db: Session, month: str, payers: set[int]) -> dict[int, Decimal]:
    saved = list(
        db.scalars(
            select(SettlementMember)
            .where(SettlementMember.month == month)
            .order_by(SettlementMember.user_id)
        )
    )
    if saved:
        return {row.user_id: row.weight for row in saved}
    users = db.scalars(
        select(User).where(User.is_active.is_(True) | User.id.in_(payers)).order_by(User.id)
    ).all()
    return {user.id: Decimal(1) for user in users}


def apply_transfers(nets: dict[int, int], transfers) -> tuple[dict[int, int], list[str]]:
    remaining, issues = nets.copy(), []
    for transfer in transfers:
        sender, recipient = transfer.from_user_id, transfer.to_user_id
        if (
            sender not in remaining
            or recipient not in remaining
            or transfer.amount_jpy > min(-remaining.get(sender, 0), remaining.get(recipient, 0))
        ):
            issues.append(f"送金記録 #{transfer.id} が再計算した精算額と一致しません")
            continue
        remaining[sender] += transfer.amount_jpy
        remaining[recipient] -= transfer.amount_jpy
    return remaining, issues


def proposals(nets: dict[int, int]) -> list[dict]:
    debtors = [[uid, -net] for uid, net in sorted(nets.items()) if net < 0]
    creditors = [[uid, net] for uid, net in sorted(nets.items()) if net > 0]
    plan, i, j = [], 0, 0
    while i < len(debtors) and j < len(creditors):
        amount = min(debtors[i][1], creditors[j][1])
        plan.append(
            {"from_user_id": debtors[i][0], "to_user_id": creditors[j][0], "amount_jpy": amount}
        )
        debtors[i][1] -= amount
        creditors[j][1] -= amount
        if debtors[i][1] == 0:
            i += 1
        if creditors[j][1] == 0:
            j += 1
    return plan


def timestamp(value):
    return value.isoformat() + "Z" if value is not None else None


def monthly_state(db: Session, month: str) -> dict:
    start, end = month_bounds(month)
    snapshot = db.get(SettlementMonth, month)
    mode = wallets.wallet_mode(db, month)
    locked = bool(snapshot and snapshot.status == "confirmed")
    drafts = db.scalar(
        select(func.count(Receipt.id)).where(
            Receipt.status == "draft", Receipt.purchase_date >= start, Receipt.purchase_date < end
        )
    )
    undated = db.scalar(
        select(func.count(Receipt.id)).where(
            Receipt.status == "draft", Receipt.purchase_date.is_(None)
        )
    )
    transfers = list(
        db.scalars(
            select(SettlementTransfer)
            .where(SettlementTransfer.month == month)
            .order_by(SettlementTransfer.id)
        )
    )
    issues, balances, weights, total = [], [], {}, 0
    if mode == "multiple":
        if locked:
            members = list(
                db.scalars(
                    select(SettlementMember)
                    .where(SettlementMember.month == month)
                    .order_by(SettlementMember.user_id)
                )
            )
            weights = {row.user_id: row.weight for row in members}
            balances = [
                {
                    "user_id": row.user_id,
                    "paid_jpy": row.paid_jpy,
                    "owed_jpy": row.owed_jpy,
                    "net_jpy": row.net_jpy,
                }
                for row in members
            ]
            total = sum(row.paid_jpy for row in members)
            if not members:
                issues.append("精算の確定データが見つかりません")
        else:
            payments = payment_rows(db, month)
            payers = {uid for _, _, uid, _ in payments if uid is not None}
            weights = member_weights(db, month, payers)
            paid = dict.fromkeys(weights, 0)
            total = sum(amount for _, amount, _, _ in payments)
            for rid, amount, payer, payment in payments:
                if payer is None or amount != payment:
                    issues.append(f"レシート #{rid} の支払記録を確認してください")
                elif payer not in paid:
                    issues.append(f"レシート #{rid} の支払者を精算参加者に追加してください")
                else:
                    paid[payer] += payment
            if weights:
                balances = [asdict(row) for row in allocate(paid, weights)]
            else:
                issues.append("精算参加者を1人以上指定してください")
    nets = {row["user_id"]: row["net_jpy"] for row in balances}
    remaining, confirmed_issues = apply_transfers(
        nets, [row for row in transfers if row.status == "confirmed"]
    )
    reserved, transfer_issues = apply_transfers(nets, transfers)
    issues = list(dict.fromkeys(issues + confirmed_issues + transfer_issues))
    payment_plan = proposals(reserved) if not issues else []
    people = {user.id: user for user in db.scalars(select(User).where(User.id.in_(weights)))}
    result = {
        "month": month,
        "wallet_mode": mode,
        "status": "confirmed" if locked else "unconfirmed",
        "total_jpy": total,
        "confirmed_at": timestamp(snapshot.confirmed_at) if snapshot else None,
        "confirmed_by": snapshot.confirmed_by if snapshot else None,
        "unconfirmed_receipt_count": drafts,
        "undated_receipt_count": undated,
        "members": [
            {
                **row,
                "weight": format(weights[row["user_id"]], "f"),
                "display_name": people[row["user_id"]].display_name,
                "is_active": people[row["user_id"]].is_active,
                "remaining_jpy": remaining[row["user_id"]],
            }
            for row in balances
        ],
        "transfers": [
            {
                "id": row.id,
                "from_user_id": row.from_user_id,
                "to_user_id": row.to_user_id,
                "amount_jpy": row.amount_jpy,
                "status": row.status,
                "transferred_at": timestamp(row.transferred_at),
                "confirmed_at": timestamp(row.confirmed_at),
            }
            for row in transfers
        ],
        "proposals": payment_plan if locked else [],
        "payment_plan": payment_plan,
        "issues": issues,
    }
    reasons = issues.copy()
    if mode != "multiple":
        reasons.append("共通財布では精算しません")
    if locked:
        reasons.append("この月は確定済みです")
    if month > wallets.current_month():
        reasons.append("未来月の精算は確定できません")
    if drafts:
        reasons.append(f"この月に確認待ちのレシートが{drafts}件あります")
    result["confirmation_blockers"] = reasons
    result["can_confirm"] = not reasons
    # Detect edits between a preview and the administrator's confirmation.
    result["calculation_token"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result
