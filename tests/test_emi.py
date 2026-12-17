from decimal import Decimal as D

import pytest

from sara import emi
from sara.emi import EmiInputError


@pytest.mark.parametrize("p,rate,n,expected", [
    (500000, 12, 36, 16607),
    (1000000, 10.5, 60, 21494),
    (100000, 0, 12, 8333),
    (100000, 12, 1, 101000),
    (5000000, 8.5, 240, 43391),
    (200000, 18, 24, 9985),          # "2 lakh, 1.5% a month, 2 years"
])
def test_vectors(p, rate, n, expected):
    assert emi.emi(p, rate, n).emi == expected


def test_zero_rate_last_instalment_absorbs_rounding():
    r = emi.emi(100000, 0, 12)
    assert r.emi == 8333 and round(r.last_emi) == 8337
    assert round(r.total_paid) == 100000 and r.total_interest == 0


def test_last_instalment_absorbs_drift_and_total_is_consistent():
    r = emi.emi(500000, 12, 36)
    assert abs(float(r.last_emi) - 16613.67) < 0.02
    assert abs(r.total_paid - (D(16607) * 35 + r.last_emi)) < D("0.0001")


@pytest.mark.parametrize("bad", [
    dict(principal=0, annual_rate=10, months=12), dict(principal=-5, annual_rate=10, months=12),
    dict(principal=1000, annual_rate=-1, months=12), dict(principal=1000, annual_rate=101, months=12),
    dict(principal=1000, annual_rate=10, months=0), dict(principal=1000, annual_rate=10, months=481),
    dict(principal=10 ** 10, annual_rate=10, months=12),
])
def test_invalid_inputs_raise(bad):
    with pytest.raises(EmiInputError):
        emi.emi(**bad)


def test_property_emi_times_n_at_least_principal_and_monotone():
    import itertools
    for p, r, n in itertools.product([10000, 250000, 3000000], [0, 6, 12, 24, 36], [1, 6, 24, 120]):
        e = emi.emi(p, r, n)
        assert e.emi * n >= p - n          # rounding can cost at most a rupee per instalment
    assert emi.emi(500000, 12, 36).emi < emi.emi(500000, 18, 36).emi
    assert emi.emi(500000, 12, 36).emi > emi.emi(500000, 12, 60).emi


def test_flat_rate_is_much_more_expensive_than_it_sounds():
    eff = emi.flat_to_effective(100000, 12, 12)
    assert D("21.4") < eff < D("21.5")
    eff3 = emi.flat_to_effective(100000, 12, 36)
    assert D("21.1") < eff3 < D("21.3")


def test_tool_wrapper_monthly_and_flat():
    out = emi.compute_for_tool(200000, 1.5, "per_month", "reducing", 2, "years")
    assert out["emi"] == 9985 and out["effective_annual_rate_percent"] == 18.0
    flat = emi.compute_for_tool(100000, 12, "per_year", "flat", 1, "years")
    assert flat["effective_annual_rate_percent"] == 21.5 and abs(flat["emi"] - 9333) <= 1


def test_flat_emi_formula():
    assert round(emi.flat_emi(100000, 12, 12)) == 9333       # (100000 + 12000) / 12
    # the tool computes the reducing EMI at the effective rate, which equals the flat EMI to the rupee
    out = emi.compute_for_tool(100000, 12, "per_year", "flat", 1, "years")
    assert abs(out["emi"] - 9333) <= 1


def test_tenure_must_be_whole_months():
    with pytest.raises(EmiInputError):
        emi.tenure_months(1.3, "years")


@pytest.mark.parametrize("n,s", [(0, "₹0"), (999, "₹999"), (1000, "₹1,000"), (16607, "₹16,607"), (500000, "₹5,00,000"),
                                 (12345678, "₹1,23,45,678"), (10000000, "₹1,00,00,000")])
def test_inr_grouping(n, s):
    assert emi.inr(n) == s
