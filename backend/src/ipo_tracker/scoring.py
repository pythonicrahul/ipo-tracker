"""Turn facts into two 0-100 scores. Every component is 0-1 or None (missing)."""
from __future__ import annotations

from statistics import median


def ramp(x: float | None, pts: list[tuple[float, float]]) -> float | None:
    """Piecewise-linear lookup, flat outside the end points."""
    if x is None:
        return None
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def mean(vals) -> float | None:
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def gmp_score(latest: float | None, previous: float | None = None) -> float | None:
    s = ramp(latest, [(-5, 0), (0, .15), (5, .35), (15, .6), (30, .85), (50, 1)])
    if s is not None and previous is not None:
        s += max(-.1, min(.1, (latest - previous) / 100))      # small nudge for the trend
    return None if s is None else max(0, min(1, s))


LONG_TERM = {"domestic_mutual_fund": 1.0, "insurance_or_pension": 1.0, "sovereign": 1.0, "foreign_long_only": .9,
             "hedge_or_trading": .3, "other": .3}


def anchor_score(f: dict | None) -> float | None:
    if not f or not f["investors"]:
        return None
    inv = f["investors"]
    w = [i["percent_of_anchor_book"] or 0 for i in inv]
    if sum(w) <= 0:
        w = [1] * len(inv)
    quality = sum(LONG_TERM[i["kind"]] * x for i, x in zip(inv, w)) / sum(w)
    funds = sum(i["kind"] == "domestic_mutual_fund" for i in inv)
    concentration = ramp(max(w) / sum(w), [(.15, 1), (.5, .3)])
    return .6 * quality + .25 * ramp(funds, [(0, 0), (8, 1)]) + .15 * concentration


def issue_pe(f: dict, price: float | None) -> float | None:
    if f.get("issue_pe"):
        return f["issue_pe"]
    eps = f.get("latest_diluted_eps")
    return price / eps if eps and eps > 0 and price else None


def valuation_score(f: dict | None, price: float | None) -> float | None:
    if not f:
        return None
    pe, peers = issue_pe(f, price), [p["pe"] for p in f["peers"] if p["pe"] and p["pe"] > 0]
    if not pe or not peers:
        return None
    return ramp(pe / median(peers), [(.5, 1), (.8, .8), (1, .5), (1.3, .2), (1.7, 0)])


def growth(series: list[float | None]) -> float | None:
    v = [x for x in series if x is not None]
    if len(v) < 2 or v[0] <= 0 or v[-1] <= 0:
        return None
    return ((v[-1] / v[0]) ** (1 / (len(v) - 1)) - 1) * 100


def fundamentals_score(f: dict | None) -> float | None:
    if not f:
        return None
    last = lambda k: next((x for x in reversed(f[k]) if x is not None), None)
    pat, cfo = last("profit_after_tax_cr"), last("operating_cash_flow_cr")
    fresh, ofs = f["fresh_issue_cr"], f["offer_for_sale_cr"]
    ofs_share = ofs / (ofs + (fresh or 0)) if ofs is not None and ofs + (fresh or 0) > 0 else None
    return mean([
        ramp(growth(f["revenue_cr"]), [(0, .1), (15, .6), (35, 1)]),
        0.0 if pat is not None and pat <= 0 else ramp(growth(f["profit_after_tax_cr"]), [(0, .1), (20, .6), (45, 1)]),
        None if cfo is None else (0.0 if cfo <= 0 else ramp(cfo / pat, [(.3, .4), (.9, 1)]) if pat and pat > 0 else .5),
        ramp(f["debt_to_equity"], [(.2, 1), (1, .6), (2.5, .1)]),
        ramp(ofs_share, [(0, 1), (.5, .6), (1, .25)]),
        {"none_or_minor": 1.0, "moderate": .5, "severe": 0.0}.get(f["litigation"]),
    ])


STANCE = {"strong_positive": 1.0, "positive": .75, "neutral": .5, "cautious": .25, "negative": 0.0}


def video_score(v: dict | None) -> float | None:
    """His own stance and rank only. The market gain he quotes is GMP again, so it is not scored."""
    if not v or not v["stance"]:
        return None
    rank = None
    if v["rank"] and v["ranked_out_of"] and v["ranked_out_of"] > 1:
        rank = 1 - (v["rank"] - 1) / (v["ranked_out_of"] - 1)
    s = STANCE[v["stance"]]
    return s if rank is None else .7 * s + .3 * rank


NEWS = {"very_positive": 1.0, "positive": .75, "mixed": .5, "negative": .2, "very_negative": 0.0}


def mood_score(nifty: dict | None, recent_listings: float | None, news: dict | None) -> float | None:
    return mean([
        ramp(nifty and nifty["pct_30d"], [(-6, 0), (0, .5), (5, 1)]),
        ramp(recent_listings, [(-5, 0), (5, .4), (25, 1)]),
        NEWS.get(news["sentiment"]) if news else None,
    ])


def demand_scores(snap) -> dict:
    if snap is None:
        return {"qib": None, "big_hni": None, "retail": None}
    return {"qib": ramp(snap["qib"], [(0, 0), (1, .1), (10, .45), (50, .8), (120, 1)]),
            "big_hni": ramp(snap["big_hni"], [(0, 0), (1, .1), (10, .45), (50, .8), (120, 1)]),
            "retail": ramp(snap["retail"], [(0, 0), (1, .2), (8, .6), (30, 1)])}


def red_flags(rhp: dict | None, news: dict | None, price: float | None) -> list[str]:
    out = []
    if rhp:
        if rhp["litigation"] == "severe":
            out.append("Severe litigation disclosed in the RHP")
        if rhp["auditor_qualification"]:
            out.append("Auditor qualification")
        if rhp["offer_for_sale_cr"] and not rhp["fresh_issue_cr"] and (valuation_score(rhp, price) or 1) < .4:
            out.append("Pure offer-for-sale priced above peers")
    if news and news["serious_concern"]:
        out.append(f"In the news: {news['serious_concern']}")
    return out


MIN_COMPLETENESS = 40


def combine(parts: dict[str, float | None], weights: dict[str, float], flags: list[str]) -> dict:
    """Weighted mean over available parts; completeness says how much of the weight had data."""
    have = {k: w for k, w in weights.items() if parts.get(k) is not None}
    total = sum(weights.values())
    raw = 100 * sum(parts[k] * w for k, w in have.items()) / sum(have.values()) if have else None
    completeness = round(100 * sum(have.values()) / total)
    if completeness < MIN_COMPLETENESS:
        raw = None          # a score from one or two inputs would mislead
    score = min(raw, 45.0) if raw is not None and flags else raw
    return dict(score=None if score is None else round(score), completeness=completeness,
                parts={k: None if parts.get(k) is None else round(100 * parts[k]) for k in weights},
                weights=weights, flags=flags, capped=bool(flags and raw and raw > 45))
