"""Historical study: final subscription vs listing-day gain for mainboard IPOs since 2022."""
from __future__ import annotations

from datetime import date

import numpy as np

from .allotment import evaluate
from .config import nse_date, now
from .db import get_meta, set_meta
from .sources import nse
from .sources.http import SourceError


def collect(db, since: str = "2022-01-01", log=print) -> int:
    """Resumable download of history. Safe to re-run: finished rows are skipped."""
    done = {r["_id"] for r in db.history.find({"$or": [{"list_open": {"$ne": None}}, {"note": "no-price"}]}, {"_id": 1})}
    todo = []
    for r in nse.past_issues():
        start, listed = nse_date(r.get("ipoStartDate")), nse_date(r.get("listingDate"))
        if r.get("securityType") != "Equity" or not start or not listed or start.isoformat() < since:
            continue
        if r["symbol"] in done or listed >= now().date():
            continue
        _, price = nse.price_band(r.get("issuePrice"))
        todo.append((listed, r["symbol"], start, nse_date(r.get("ipoEndDate")), price))
    todo.sort()
    log(f"{len(todo)} issues to fetch, {len(done)} already stored")
    prices: dict[date, dict | None] = {}
    for n, (listed, sym, start, end, price) in enumerate(todo, 1):
        try:
            if listed not in prices:
                prices = {listed: nse.daily_prices(listed)}
            px = (prices[listed] or {}).get(sym)
            s = nse.subscription(sym) or {}
        except SourceError as e:
            log(f"  {sym}: {e}")
            continue
        db.history.replace_one({"_id": sym}, dict(_id=sym, start=start.isoformat(), end=end and end.isoformat(),
               listing_date=listed.isoformat(), issue_price=price,
               **{k: s.get(k) for k in ("qib", "hni", "big_hni", "small_hni", "retail")},
               list_open=px and px[0], list_close=px and px[1], note=None if px else "no-price"), upsert=True)
        if n % 25 == 0:
            log(f"  {n}/{len(todo)}")
    return len(todo)


def rows(db) -> list[dict]:
    out = []
    for d in db.history.find({"list_open": {"$gt": 0}, "issue_price": {"$gt": 0}}).sort("start", 1):
        if any(d.get(k) is None for k in ("qib", "big_hni", "small_hni", "retail")):
            continue
        d["gain"] = (d["list_open"] / d["issue_price"] - 1) * 100
        if -60 < d["gain"] < 400:   # outside this the issue price or symbol is almost surely wrong
            out.append(d)
    return out


def _x(d) -> list[float]:
    return [1.0, np.log1p(d["qib"]), np.log1p(d["big_hni"]), np.log1p(d["retail"])]


def fit(train: list[dict]) -> list[float]:
    y = np.clip([d["gain"] for d in train], -40, 120)     # keep a few huge listings from dominating
    return np.linalg.lstsq(np.array([_x(d) for d in train]), y, rcond=None)[0].tolist()


def predict(coef: list[float], d) -> float:
    return float(np.clip(np.dot(coef, _x(d)), -20, 100))     # never extrapolate past what history shows


def per_application(d: dict, tax: float = 20.8) -> float:
    """Average after-tax profit of one big-HNI bid (lot size is not in history, so use Rs 2L/10L units)."""
    return evaluate("big_hni", d["big_hni"], d["issue_price"], 1, d["gain"], tax, 0).expected_profit


def summarise(group: list[dict]) -> dict:
    if not group:
        return {"n": 0}
    g = np.array([d["gain"] for d in group])
    return dict(n=len(group), mean=round(float(g.mean()), 1), median=round(float(np.median(g)), 1),
                loss_pct=round(float((g < 0).mean() * 100)), worst=round(float(g.min()), 1),
                rupees_each=round(float(np.mean([per_application(d) for d in group]))))


def report(db) -> dict:
    data = rows(db)
    train, test = [d for d in data if d["start"] < "2026"], [d for d in data if d["start"] >= "2026"]
    if len(train) < 50:
        raise RuntimeError(f"only {len(train)} usable past issues; download history first")
    coef = fit(train)
    rules = {"every IPO": lambda d: True}
    for q, b in ((5, 5), (10, 10), (20, 20), (50, 10), (50, 50), (100, 100)):
        rules[f"QIB {q}x+ and big HNI {b}x+"] = lambda d, q=q, b=b: d["qib"] >= q and d["big_hni"] >= b
    rules["IPOs that missed the 10x rule"] = lambda d: not (d["qib"] >= 10 and d["big_hni"] >= 10)
    for cut in (5, 10, 20):
        rules[f"predicted gain of {cut}% or more"] = lambda d, cut=cut: predict(coef, d) >= cut
    table = [{"rule": k, "before": summarise([d for d in train if f(d)]), "after": summarise([d for d in test if f(d)])}
             for k, f in rules.items()]
    passed = [d for d in data if d["qib"] >= 10 and d["big_hni"] >= 10]
    bands = [{"band": f"{lo}x to {hi}x" if hi else f"{lo}x or more", **summarise([d for d in passed if lo <= d["qib"] < (hi or 1e9)])}
             for lo, hi in ((10, 20), (20, 50), (50, 100), (100, None))]
    err = [predict(coef, d) - d["gain"] for d in test]
    corr = float(np.corrcoef([predict(coef, d) for d in test], [d["gain"] for d in test])[0, 1]) if len(test) > 2 else None
    out = dict(made=now().isoformat(), coef=coef, train=len(train), test=len(test), rules=table, bands=bands,
               test_mean_abs_error=round(float(np.mean(np.abs(err))), 1) if err else None,
               test_correlation=round(corr, 2) if corr is not None else None,
               p5_gain=round(float(np.percentile([d["gain"] for d in data], 5)), 1))
    set_meta(db, "calibration", out)
    return out


def calibration(db) -> dict | None:
    return get_meta(db, "calibration")
