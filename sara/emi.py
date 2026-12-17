"""EMI engine. Pure functions, Decimal arithmetic, no model involved.

The model never does this arithmetic. It extracts (amount, rate, tenure) from the
conversation; this module computes; the guard checks the reply repeats our figure.

Conventions (see research/02-finance-kb.md section 4):
  * reducing balance, monthly compounding:  EMI = P r (1+r)^n / ((1+r)^n - 1)
  * rate 0 is a separate branch (the formula divides by zero)
  * the EMI is rounded to the rupee; the LAST instalment absorbs the difference
  * flat-rate quotes (common with informal lenders) are converted to the effective
    yearly rate on a reducing balance so the user can compare like with like
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 50

MAX_MONTHS = 480
D = Decimal


class EmiInputError(ValueError):
    """Bad or implausible loan inputs. The message is safe to show the model."""


@dataclass(frozen=True)
class EmiResult:
    principal: Decimal
    annual_rate: Decimal          # percent, reducing-balance equivalent
    months: int
    emi_exact: Decimal
    emi: int                      # rounded to the rupee, what the lender quotes
    last_emi: Decimal             # final instalment after rounding drift
    total_paid: Decimal
    total_interest: Decimal

    def as_dict(self) -> dict:
        return {
            "principal": int(self.principal),
            "annual_rate_percent": float(self.annual_rate.quantize(D("0.01"))),
            "months": self.months,
            "emi": self.emi,
            "emi_exact": float(self.emi_exact.quantize(D("0.01"))),
            "last_emi": float(self.last_emi.quantize(D("0.01"))),
            "total_paid": float(self.total_paid.quantize(D("1"), ROUND_HALF_UP)),
            "total_interest": float(self.total_interest.quantize(D("1"), ROUND_HALF_UP)),
        }


def _validate(principal: Decimal, annual_rate: Decimal, months: int) -> None:
    if principal <= 0:
        raise EmiInputError("loan amount must be more than zero")
    if principal > D("1000000000"):
        raise EmiInputError("loan amount looks too large (over 100 crore); please confirm it")
    if annual_rate < 0 or annual_rate > 100:
        raise EmiInputError("yearly interest rate must be between 0% and 100%")
    if not isinstance(months, int) or months < 1 or months > MAX_MONTHS:
        raise EmiInputError(f"tenure must be between 1 and {MAX_MONTHS} months")


def _emi_exact(principal: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    if annual_rate == 0:
        return principal / months
    r = annual_rate / D(1200)
    f = (1 + r) ** months
    return principal * r * f / (f - 1)


def emi(principal, annual_rate, months: int) -> EmiResult:
    """Reducing-balance EMI. `annual_rate` is percent per year."""
    p, a = D(str(principal)), D(str(annual_rate))
    _validate(p, a, months)
    exact = _emi_exact(p, a, months)
    rounded = int(exact.quantize(D("1"), ROUND_HALF_UP))
    # Walk the loan with the rounded EMI; the last instalment absorbs the drift.
    r = a / D(1200)
    bal = p
    for _ in range(months - 1):
        bal = bal * (1 + r) - rounded
    last = bal * (1 + r)
    total = D(rounded) * (months - 1) + last
    return EmiResult(p, a, months, exact, rounded, last, total, total - p)


def flat_emi(principal, flat_rate_per_year, months: int) -> Decimal:
    """Flat-rate EMI: interest on the full principal for the whole tenure."""
    p, f = D(str(principal)), D(str(flat_rate_per_year))
    _validate(p, f, months)
    return (p + p * f / 100 * D(months) / 12) / months


def effective_rate_from_emi(principal, emi_amount, months: int) -> Decimal:
    """Reducing-balance annual % that gives this EMI (bisection; exact enough to 4 dp)."""
    p, e = D(str(principal)), D(str(emi_amount))
    if e * months <= p:
        return D(0)
    lo, hi = D(0), D(400)
    for _ in range(200):
        mid = (lo + hi) / 2
        if _emi_exact(p, mid, months) < e:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def flat_to_effective(principal, flat_rate_per_year, months: int) -> Decimal:
    return effective_rate_from_emi(principal, flat_emi(principal, flat_rate_per_year, months), months)


# ---- the tool-facing wrapper -------------------------------------------------

def annualise_rate(rate_percent, period: str) -> Decimal:
    r = D(str(rate_percent))
    if period in ("year", "per_year", "yearly", "annual", "pa"):
        return r
    if period in ("month", "per_month", "monthly"):
        return r * 12            # informal quotes: "2 rupaye sekda" = 2% a month = 24% a year
    raise EmiInputError("rate period must be per_year or per_month")


def tenure_months(value, unit: str) -> int:
    v = D(str(value))
    if unit in ("month", "months"):
        m = v
    elif unit in ("year", "years"):
        m = v * 12
    else:
        raise EmiInputError("tenure unit must be months or years")
    if m != m.to_integral_value():
        raise EmiInputError("tenure must be a whole number of months")
    return int(m)


def compute_for_tool(principal, rate_percent, rate_period: str, rate_basis: str,
                     tenure_value, tenure_unit: str) -> dict:
    """What the `calc_emi` tool returns. Echoes the interpreted inputs so the user can confirm."""
    p = D(str(principal))
    quoted = D(str(rate_percent))
    months = tenure_months(tenure_value, tenure_unit)
    annual_quoted = annualise_rate(quoted, rate_period)
    out: dict = {
        "interpreted": {
            "principal": int(p) if p == p.to_integral_value() else float(p),
            "quoted_rate_percent": float(quoted),
            "quoted_rate_period": rate_period,
            "rate_basis": rate_basis,
            "months": months,
        }
    }
    if rate_basis == "flat":
        flat_e = flat_emi(p, annual_quoted, months)
        eff = effective_rate_from_emi(p, flat_e, months)
        res = emi(p, eff, months)
        out.update(res.as_dict())
        out["flat_quote_annual_percent"] = float(annual_quoted)
        out["effective_annual_rate_percent"] = float(eff.quantize(D("0.1")))
        out["note"] = "flat rate: interest is charged on the full amount for the whole tenure, so the real yearly cost is the effective rate"
    elif rate_basis == "reducing":
        res = emi(p, annual_quoted, months)
        out.update(res.as_dict())
        out["effective_annual_rate_percent"] = float(annual_quoted)
        if rate_period in ("month", "per_month", "monthly"):
            out["note"] = f"{quoted}% a month is {annual_quoted}% a year"
    else:
        raise EmiInputError("rate basis must be reducing or flat")
    return out


# ---- formatting ---------------------------------------------------------------

def inr(amount) -> str:
    """₹ with Indian digit grouping: 1234567 -> ₹12,34,567."""
    n = int(D(str(amount)).quantize(D("1"), ROUND_HALF_UP))
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) <= 3:
        return f"{sign}₹{s}"
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return f"{sign}₹{','.join(parts)},{tail}"
