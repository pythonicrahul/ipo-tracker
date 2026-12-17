"""Allotment odds and expected rupees.

Rule modelled (issues since April 2022): every HNI allottee gets at least the minimum HNI
application (just over Rs 2 lakh) while shares last; if there are too many applicants, a draw of
lots picks them; anything left over is shared proportionately.

We only know shares bid, not the number of applicants, so we assume everyone bids the category
minimum. That is the most crowded case, which makes these odds a floor rather than a promise.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

LAKH = 100_000


def lots_above(amount: float, price: float, lot: int) -> int:
    """Smallest number of shares, in whole lots, worth strictly more than `amount`."""
    return (int(amount // (price * lot)) + 1) * lot


@dataclass
class Option:
    category: str
    shares_bid: int
    amount: float            # rupees blocked
    times: float             # subscription
    odds: float              # chance of getting any shares
    shares_if_allotted: float
    expected_profit: float   # after tax, averaged over winning and losing
    profit_if_allotted: float
    worst_case: float        # loss if allotted and it lists badly

    def dict(self):
        return asdict(self)


def evaluate(category: str, times: float, price: float, lot: int, gain_pct: float,
             tax_pct: float, bad_pct: float) -> Option:
    min_hni = lots_above(2 * LAKH, price, lot)
    bid, minimum = {
        "big_hni": (lots_above(10 * LAKH, price, lot), min_hni),
        "small_hni": (min_hni, min_hni),
        "retail": (lot, lot),
    }[category]
    if times <= 1:
        odds, got = 1.0, float(bid)
    else:
        odds = min(1.0, bid / (minimum * times))
        got = float(minimum) if odds < 1 else bid / times
    gross = got * price * gain_pct / 100
    net = gross * (1 - tax_pct / 100) if gross > 0 else gross
    return Option(category, bid, bid * price, times, odds, got, net * odds, net, got * price * bad_pct / 100)


def options(snap, price: float, lot: int, gain_pct: float, tax_pct: float, bad_pct: float) -> list[Option]:
    """All categories with data, best expected profit first."""
    out = [evaluate(c, snap[c], price, lot, gain_pct, tax_pct, bad_pct)
           for c in ("big_hni", "small_hni", "retail") if snap[c] is not None]
    return sorted(out, key=lambda o: o.expected_profit, reverse=True)
