from decimal import Decimal

import pytest

from backend.settlement import allocate


def test_agreed_example():
    result = allocate({1: 35000, 2: 15000}, {1: Decimal(1), 2: Decimal(1)})
    assert [m.net_jpy for m in result] == [10000, -10000]


def test_remainder_goes_in_user_id_order():
    result = allocate({8: 101, 2: 0, 5: 0}, {8: Decimal(1), 2: Decimal(1), 5: Decimal(1)})
    assert [(m.user_id, m.owed_jpy) for m in result] == [(2, 34), (5, 34), (8, 33)]
    assert sum(m.net_jpy for m in result) == 0


def test_weighted_allocation_preserves_total():
    for total in range(100):
        result = allocate({1: total, 2: 0}, {1: Decimal("0.1"), 2: Decimal("0.3")})
        assert sum(m.owed_jpy for m in result) == total
        assert sum(m.net_jpy for m in result) == 0


@pytest.mark.parametrize("weight", [Decimal(0), Decimal(-1), Decimal("NaN"), Decimal("Infinity")])
def test_invalid_weight(weight):
    with pytest.raises(ValueError):
        allocate({1: 10}, {1: weight})


@pytest.mark.parametrize(
    "paid,weights",
    [
        ({}, {}),
        ({1: -1}, {1: Decimal(1)}),
        ({1: True}, {1: Decimal(1)}),
        ({1: 1.5}, {1: Decimal(1)}),
        ({1: 1}, {2: Decimal(1)}),
    ],
)
def test_invalid_payments(paid, weights):
    with pytest.raises(ValueError):
        allocate(paid, weights)
