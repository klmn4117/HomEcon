from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction


@dataclass(frozen=True)
class MemberBalance:
    user_id: int
    paid_jpy: int
    owed_jpy: int
    net_jpy: int


def allocate(paid: dict[int, int], weights: dict[int, Decimal]) -> list[MemberBalance]:
    """Pure calculation; monthly persistence and transfer workflow are separate work."""
    if not weights or set(paid) != set(weights):
        raise ValueError("Payments and participants must have exactly the same users")
    if any(type(uid) is not int or uid <= 0 for uid in paid):
        raise ValueError("User IDs must be positive integers")
    if any(type(amount) is not int or amount < 0 for amount in paid.values()):
        raise ValueError("Payments must be nonnegative integer JPY")
    if any(not isinstance(w, Decimal) or not w.is_finite() or w < 0 for w in weights.values()):
        raise ValueError("Weights must be finite nonnegative Decimals")
    # Fraction avoids decimal context precision changing who receives a remainder yen.
    ratios = {uid: Fraction(w) for uid, w in weights.items()}
    total, weight_sum = sum(paid.values()), sum(ratios.values())
    if not weight_sum:
        raise ValueError("At least one participant must have a positive weight")
    owed = {uid: int(total * weight / weight_sum) for uid, weight in ratios.items()}
    eligible = sorted(uid for uid, weight in ratios.items() if weight > 0)
    for uid in eligible[: total - sum(owed.values())]:
        owed[uid] += 1
    return [MemberBalance(uid, paid[uid], owed[uid], paid[uid] - owed[uid]) for uid in sorted(paid)]
