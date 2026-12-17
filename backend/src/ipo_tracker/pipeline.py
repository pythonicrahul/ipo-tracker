"""The jobs (collect, read, judge, alert, follow up) and the rule for when each one is due."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

from pymongo import DESCENDING

from . import alerts, allotment, backtest, lifecycle, phone, scoring
from .analysis import extract
from .config import IST, Settings, hhmm, now
from .db import get_fact, get_meta, get_settings, latest_snapshot, put_fact, set_meta
from .llm.providers import Unavailable, check_ready, spent_this_month
from .sources import nse, web, youtube
from .sources.http import SourceError, get

log = logging.getLogger(__name__)
PROBLEMS = (SourceError, Unavailable)
MAX_TRIES = 4
CAPTION_TRIES = 6       # hourly; captions can take a while, and YouTube refuses them to some servers


# ---------- calendar ----------

def trading_day(db, d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in get_meta(db, "holidays", [])


def add_trading_days(db, d: date, n: int) -> date:
    while n:
        d += timedelta(days=1)
        n -= trading_day(db, d)
    return d


def live_issues(db) -> list[dict]:
    return list(db.issues.find({"end": {"$gte": now().date().isoformat()}}).sort([("start", 1), ("_id", 1)]))


# ---------- collecting ----------

def discover(db) -> str:
    set_meta(db, "holidays", nse.trading_holidays())
    known, found = {r["_id"] for r in db.issues.find({}, {"_id": 1})}, nse.issues()
    for i in found:
        row = {k: v for k, v in i.items() if k != "symbol"} | {"updated": now().isoformat()}
        try:
            row |= nse.detail(i["symbol"])
        except SourceError as e:
            log.warning("detail %s: %s", i["symbol"], e)
        db.issues.update_one({"_id": i["symbol"]}, {"$set": row}, upsert=True)
    new = [i["symbol"] for i in found if i["symbol"] not in known]
    if new:     # a video may have covered this IPO before NSE listed it: read unmatched videos again
        db.videos.update_many({"published": {"$gte": (now() - timedelta(days=10)).isoformat()}, "views.symbol": None,
                               "status": "done"}, {"$set": {"status": "fetched"}})
    return f"{len(found)} mainboard IPOs, {len(new)} new"


def update_gmp(db) -> str:
    quotes, n = [q for q in web.gmp() if q["type"] == "Mainboard"], 0
    live = live_issues(db)
    for i in live:
        q = next((q for q in quotes if q["pct"] is not None and web.same_company(q["name"], i["name"])), None)
        if q:
            brand = re.search(r"\(([\w ]{3,30})\)", q["name"])
            if brand:
                db.issues.update_one({"_id": i["_id"]}, {"$addToSet": {"aliases": brand.group(1)}})
            db.gmp.insert_one(dict(symbol=i["_id"], ts=now().isoformat(), premium=q["premium"], pct=q["pct"],
                                   source_updated=q["updated"]))
            n += 1
    known = [i["name"] for i in db.issues.find({}, {"name": 1})]
    set_meta(db, "pipeline", [dict(name=q["name"], opens=q.get("openDate"), closes=q.get("closeDate"), band=q.get("priceBand"),
                                   pct=q["pct"]) for q in quotes if q.get("status") == "Upcoming"
                              and "invit" not in q["name"].lower() and "reit" not in q["name"].lower().split()
                              and not any(web.same_company(q["name"], k) for k in known)])
    return f"quotes for {n} of {len(live)} live IPOs"


def match_symbol(view: dict, candidates: list[dict]) -> str | None:
    """Name match in code first; the model's suggestion only for brand names like Fibe."""
    by_name = [c["_id"] for c in candidates if web.same_company(view["name"], c["name"])]
    if len(by_name) == 1:
        return by_name[0]
    return view["symbol"] if view["symbol"] in {c["_id"] for c in candidates} else None


def update_videos(db) -> str:
    cfg, cutoff = get_settings(db), (now() - timedelta(days=8)).isoformat()
    for v in youtube.recent_videos(cfg.youtube_channel_id):
        if youtube.is_ipo_title(v["title"]) and v["published"] >= cutoff:
            db.videos.update_one({"_id": v["video_id"]}, {"$setOnInsert": dict(
                title=v["title"], published=v["published"], status="new", tries=0, segments=None, moments=[], views=[])}, upsert=True)
    week = (now().date() - timedelta(days=8)).isoformat()
    candidates = list(db.issues.find({"end": {"$gte": week}}, {"name": 1, "aliases": 1}).sort("_id", 1))
    captions, why = 0, ""
    for v in db.videos.find({"published": {"$gte": cutoff}}):
        found = [c["_id"] for c in candidates if web.in_title(v["title"], c["name"], c["_id"], c.get("aliases") or [])]
        db.videos.update_one({"_id": v["_id"]}, {"$set": {"matched": found}})
        if v.get("segments") or v.get("caption_tries", 0) >= CAPTION_TRIES:
            continue
        try:
            seg = youtube.transcript(v["_id"])
        except SourceError as e:
            why = str(e)
            db.videos.update_one({"_id": v["_id"]}, {"$inc": {"caption_tries": 1}})
            continue
        db.videos.update_one({"_id": v["_id"]}, {"$set": {"segments": seg, "moments": youtube.key_moments(seg), "status": "fetched"}})
        captions += 1
    total = db.videos.count_documents({"published": {"$gte": cutoff}})
    matched = db.videos.count_documents({"published": {"$gte": cutoff}, "matched": {"$ne": []}})
    summary = f"{total} IPO videos this week, {matched} matched to a tracked IPO" + (f"; captions pending: {why}" if why else "")
    if not cfg.ai_enabled:
        return summary
    done, why = 0, ""
    for v in db.videos.find({"status": "fetched", "published": {"$gte": cutoff}}):
        if v["tries"] >= MAX_TRIES:
            continue
        before = spent_this_month(db)
        try:
            facts = extract.video(db, v["title"], " ".join(t for _, t in v["segments"]), candidates)
        except PROBLEMS as e:
            why = str(e)
            if spent_this_month(db) > before:      # cap only attempts that cost money
                db.videos.update_one({"_id": v["_id"]}, {"$inc": {"tries": 1}})
            continue
        views = [view | {"symbol": match_symbol(view, candidates)} for view in facts["ipos"]]
        db.videos.update_one({"_id": v["_id"]}, {"$set": {"views": views, "status": "done", "tries": 0}})
        done += 1
    waiting = db.videos.count_documents({"status": "fetched", "published": {"$gte": cutoff}})
    return f"{summary}; {done} read by AI" + (f", {waiting} waiting: {why}" if waiting else "")


def _once(db, task: str, symbol: str, kind: str, fn) -> str | None:
    """Run an extraction unless we already have it. Returns the reason if it is still missing."""
    if get_fact(db, symbol, kind):
        return None
    state = get_fact(db, symbol, kind + "_tries") or {"n": 0, "why": ""}
    if state["n"] >= MAX_TRIES:
        return state["why"]
    before, failed = spent_this_month(db), 0
    try:
        check_ready(db, task)
        put_fact(db, symbol, kind, fn())
        return None
    except PROBLEMS as e:
        why = str(e)
    except Exception as e:                                  # malformed PDF and the like
        log.exception("%s %s", symbol, kind)
        why, failed = f"could not read it ({type(e).__name__})", 1
    put_fact(db, symbol, kind + "_tries", {"n": state["n"] + max(failed, int(spent_this_month(db) > before)), "why": why})
    return why


def _rhp_pdf(i: dict) -> bytes:
    url = (i.get("urls") or {}).get("rhp")
    if url:
        try:
            pdfs = nse.pdfs_from_zip(url)
            named = [b for n, b in pdfs.items() if re.search(r"RED.?HERRING|RHP|PROSPECTUS", n, re.I) and "GID" not in n.upper()]
            if pdfs:
                return max(named or pdfs.values(), key=len)
        except SourceError as e:
            log.info("NSE RHP failed, trying SEBI: %s", e)
    page = web.sebi_rhp_page(i["name"])
    m = page and re.search(r"https://www\.sebi\.gov\.in/sebi_data/attachdocs/[^'\"&\s]+\.pdf", get(page).text)
    if not m:
        raise SourceError("RHP not published yet")
    return get(m.group()).content


def research(db) -> str:
    today = now().date()
    try:
        set_meta(db, "nifty", nse.nifty_mood())
    except SourceError as e:
        log.warning("nifty: %s", e)
    missing, n, ai = 0, 0, get_settings(db).ai_enabled
    for i in live_issues(db):
        wait = (date.fromisoformat(i["start"]) - today).days
        if wait > 4 or (i.get("mine") or {}).get("status") == "skipped":
            continue
        if not ai:          # just collect headlines to show; nothing is interpreted
            if (get_fact(db, i["_id"], "headlines") or {}).get("day") != today.isoformat():
                try:
                    items = web.headlines(i["name"], 6)
                    put_fact(db, i["_id"], "headlines", {"day": today.isoformat(), "links": [
                        {"title": x["title"], "link": x["link"]} for x in items if x["link"].startswith("https://")]})
                except SourceError:
                    missing += 1
            n += 1
            continue
        sym, name, anchor_url, n = i["_id"], i["name"], (i.get("urls") or {}).get("anchor"), n + 1
        gaps = {"RHP": _once(db, "rhp", sym, "rhp", lambda: extract.rhp(db, sym, name, i["price_high"], _rhp_pdf(i)))}
        if anchor_url and wait <= 1:
            gaps["Anchor list"] = _once(db, "anchors", sym, "anchor", lambda: extract.anchors(db, sym, name, nse.pdfs_from_zip(anchor_url)))
        elif not get_fact(db, sym, "anchor"):
            gaps["Anchor list"] = "not published yet"

        def read_news():
            items = web.headlines(name)
            if not items:
                raise SourceError("no recent headlines")
            return extract.news(db, sym, name, items) | {"links": [{"title": x["title"], "link": x["link"]} for x in items[:5]]}
        gaps["News"] = _once(db, "news", sym, f"news:{today.isoformat()}", read_news)
        gaps = {k: v for k, v in gaps.items() if v}
        db.issues.update_one({"_id": sym}, {"$set": {"gaps": gaps}})
        missing += len(gaps)
    if not ai:
        return f"headlines for {n} IPOs" + (f", {missing} failed" if missing else "")
    return f"{n} IPOs researched" + (f", {missing} documents still missing" if missing else "")


def watch(db) -> str:
    today, n, bad = now().date().isoformat(), 0, []
    for i in db.issues.find({"start": {"$lte": today}, "end": {"$gte": today}}):
        try:
            s = nse.subscription(i["_id"])
        except SourceError as e:
            bad.append(f"{i['_id']}: {e}")
            continue
        last = latest_snapshot(db, i["_id"])
        if s and not (last and last["source_time"] == s["source_time"]):     # NSE has published something new
            db.snapshots.insert_one(dict(symbol=i["_id"], ts=now().isoformat(),
                                         **{k: s.get(k) for k in ("source_time", "qib", "hni", "big_hni", "small_hni", "retail", "total")}))
        n += bool(s)
    if bad and not n:
        raise SourceError("; ".join(bad))
    return f"{n} IPOs checked" + (f"; failed {', '.join(bad)}" if bad else "")


# ---------- judging ----------

def best_video(db, i: dict, ai: bool) -> dict | None:
    """The one you picked, else his newest video that gives an opinion, else his newest on this IPO.

    He also posts short overviews without any view; those must not replace a real review.
    Your own reading of his view beats the AI's."""
    sym, yours = i["_id"], i.get("view") or {}
    if yours.get("video_id"):
        v = db.videos.find_one({"_id": yours["video_id"]})
    else:
        found = list(db.videos.find({"$or": [{"matched": sym}] + ([{"views.symbol": sym}] if ai else [])}).sort("published", DESCENDING))
        opinion = [x for x in found if any(m["label"] in ("His advice", "Listing gain talk") for m in x.get("moments") or [])]
        v = (opinion or found or [None])[0]
    if not v:
        return None
    read = next((x for x in v.get("views") or [] if x["symbol"] == sym), None) if ai else None
    out = dict(id=v["_id"], url=f"https://www.youtube.com/watch?v={v['_id']}", title=v["title"], published=v["published"],
               several=len(v.get("matched") or []) > 1 or bool(re.search(r"\bvs\b|ranking", v["title"], re.I)),
               moments=[m | {"url": f"https://www.youtube.com/watch?v={v['_id']}&t={m['t']}s"} for m in v.get("moments") or []],
               captions=bool(v.get("segments")), stance=None, source=None, rank=None, ranked_out_of=None, summary=None, his_positives=[], his_risks=[])
    if read:
        out |= {k: read[k] for k in ("stance", "rank", "ranked_out_of", "summary", "his_positives", "his_risks")} | {"source": "ai"}
    if yours.get("stance"):
        out |= {"stance": yours["stance"], "source": "you"}
    return out


def recent_listing_gain(db) -> float | None:
    since = (now().date() - timedelta(days=60)).isoformat()
    g = [(h["list_open"] / h["issue_price"] - 1) * 100 for h in db.history.find(
        {"list_open": {"$gt": 0}, "issue_price": {"$gt": 0}, "listing_date": {"$gte": since}}).sort("listing_date", -1).limit(10)]
    return sum(g) / len(g) if len(g) >= 3 else None


def assess(db, i: dict, which: str | None = None) -> dict:
    """Everything the UI and emails show. Same stored data and clock in, same answer out."""
    cfg, sym, price, at = get_settings(db), i["_id"], i["price_high"], now()
    ai = cfg.ai_enabled
    which = which or ("final" if i["start"] <= at.date().isoformat() else "research")
    rhp, anchor = (get_fact(db, sym, "rhp"), get_fact(db, sym, "anchor")) if ai else (None, None)
    video = best_video(db, i, ai)
    n = db.facts.find_one({"symbol": sym, "kind": {"$regex": r"^news:[\d-]+$"}}, sort=[("kind", DESCENDING)])
    news = n["body"] if n and ai else None
    headlines = (news or get_fact(db, sym, "headlines") or {}).get("links", [])
    quotes = list(db.gmp.find({"symbol": sym}, {"_id": 0}).sort("ts", -1).limit(200))
    gmp = quotes[0] if quotes and quotes[0]["ts"] >= (at - timedelta(days=2)).isoformat() else None
    older = next((q for q in quotes if gmp and q["ts"] <= (at - timedelta(hours=20)).isoformat()), None)
    snap = latest_snapshot(db, sym)
    parts = dict(gmp=scoring.gmp_score(gmp and gmp["pct"], older and older["pct"]), anchor=scoring.anchor_score(anchor),
                 valuation=scoring.valuation_score(rhp, price), fundamentals=scoring.fundamentals_score(rhp),
                 video=scoring.video_score(video), mood=scoring.mood_score(get_meta(db, "nifty"), recent_listing_gain(db), news))
    if which == "final":
        parts |= scoring.demand_scores(snap)
    flags = scoring.red_flags(rhp, news, price)
    card = scoring.combine(parts, cfg.weights_final if which == "final" else cfg.weights_research, flags) if ai else None
    cal, estimates = backtest.calibration(db), {}
    if gmp:
        estimates["grey market"] = gmp["pct"]
    # History holds final figures, so only compare on or after the closing day.
    if which == "final" and i["end"] <= at.date().isoformat() and cal and snap and None not in (snap["qib"], snap["big_hni"], snap["retail"]):
        estimates["past IPOs with similar demand"] = backtest.predict(cal["coef"], snap)
    gain, lot = scoring.mean(estimates.values()), i.get("lot")
    bad = min(cal["p5_gain"] if cal else cfg.bad_listing_pct, 0)
    opts = ([o.dict() for o in allotment.options(snap, price, lot, gain or 0, cfg.tax_pct, bad)]
            if snap and lot and price and (gain is not None or not ai) else [])
    if gain is None:        # odds are still known; rupees are not
        opts = [o | dict(expected_profit=None, profit_if_allotted=None) for o in opts]
    gaps = dict(i.get("gaps") or {}) if ai else {}
    if not video:
        gaps["Anant Ladha video"] = "none matched yet"
    if not gmp:
        gaps["Grey market premium"] = "no current quote"
    end = date.fromisoformat(i["end"])
    a = dict(i={k: v for k, v in i.items()}, stage=which, ai=ai, card=card, headlines=headlines,
             crossed=crossed(snap, cfg), rule={"qib": cfg.trigger_qib, "big_hni": cfg.trigger_big_hni}, rhp=rhp, anchor=anchor, video=video, news=news, gmp=gmp,
             gmp_before=older["pct"] if older else None, snap=snap, estimates=estimates, gain=gain, options=opts,
             show_odds=i["end"] <= at.date().isoformat(),      # earlier, few have bid and the odds look far too good
             issue_pe=scoring.issue_pe(rhp, price) if rhp else None, peers=[p for p in (rhp or {}).get("peers", []) if p["pe"]],
             gaps=gaps, funds=allotment.lots_above(10 * allotment.LAKH, price, lot) * price if lot and price else None,
             allotment_day=add_trading_days(db, end, 1).isoformat(), listing_day=add_trading_days(db, end, 3).isoformat(),
             cutoff=lifecycle.clock(cfg.bank_cutoff), decision_time=lifecycle.clock(cfg.decision_time))
    a["decision"] = decide(a, cfg, at)
    a["meta"] = {"score": card and card["score"], "gain": gain, "video": bool(video), "anchor": bool(anchor), "verdict": a["decision"]["verdict"]}
    return a


def crossed(snap: dict | None, cfg: Settings) -> bool:
    return bool(snap) and (snap["qib"] or 0) >= cfg.trigger_qib and (snap["big_hni"] or 0) >= cfg.trigger_big_hni


def decide(a: dict, cfg: Settings, at: datetime) -> dict:
    """Plain rules, in order. Returns {verdict, headline, reasons, option}.

    Without AI only two things decide: your demand rule, and whether he is negative.
    With AI the score, expected gain and red flags can also veto."""
    c, snap, why = a["card"], a["snap"], []
    out = lambda v, h, r, o=None: dict(verdict=v, headline=h, reasons=r, option=o)
    if not snap:
        return out("NO DATA", "No subscription data yet", ["NSE has not published bids for this IPO"])
    src = snap["source_time"]
    if not src or at - datetime.fromisoformat(src) > timedelta(minutes=90):
        return out("NO DATA", "Subscription data is stale: check NSE yourself",
                   ["Last NSE update: " + (datetime.fromisoformat(src).strftime("%d %b, %I:%M %p") if src else "unknown")])
    view, low = (a["video"] or {}).get("stance"), a["gain"] is not None and a["gain"] < cfg.min_expected_gain_pct
    if view == "negative":
        why.append("Anant Ladha is negative on it")
    if a["ai"]:
        if c["flags"]:
            why.append("Red flag: " + "; ".join(c["flags"]))
        if c["completeness"] < 50:
            why.append(f"Only {c['completeness']}% of the inputs are available")
        if c["score"] is None or c["score"] < cfg.min_score:
            why.append(f"Score {'is not available' if c['score'] is None else c['score']}, and your minimum is {cfg.min_score:g}")
        if a["gain"] is None:
            why.append("No listing-gain estimate is available")
        elif low:
            why.append(f"Expected listing gain {a['gain']:.1f}% is below {cfg.min_expected_gain_pct:g}%")
    if why:
        if not crossed(snap, cfg) and view != "negative" and not (a["ai"] and c["flags"]):
            why.append("If demand jumps and crosses your rule, you will get a fresh alert")
        return out("SKIP", "Skip", why)
    if not crossed(snap, cfg):
        return out("WAIT", "Not yet: demand is below your rule", [
            f"QIB {snap['qib'] or 0:.1f}x (need {cfg.trigger_qib:g}x), big HNI {snap['big_hni'] or 0:.1f}x (need {cfg.trigger_big_hni:g}x)",
            f"If both cross before {lifecycle.clock(cfg.bank_cutoff)}, you will get an alert. Otherwise skip"])
    if not a["options"]:
        return out("NO DATA", "Cannot work out odds", ["Lot size or price missing"])
    o = a["options"][0]
    if not o["expected_profit"] or o["expected_profit"] <= 0:       # a loss is expected, so the ranking would favour the smallest bid
        o = next((x for x in a["options"] if x["category"] == "big_hni"), o)
    why = ["Passes your demand rule" + (", minimum score and minimum expected gain" if a["ai"] else "")]
    why.append({None: "Anant Ladha has a video on it" if a["video"] else "No video from Anant Ladha found", "cautious": "Note: Anant Ladha is cautious",
                "neutral": "Anant Ladha is neutral"}.get(view, "Anant Ladha is positive"))
    if low:
        why.append(f"Warning: the estimated listing gain is only {a['gain']:.1f}%")
    return out("APPLY", f"Apply in {lifecycle.CATEGORY[o['category']]}", why, o)


# ---------- alerts ----------

def push_version(a: dict, kind: str) -> dict:
    """The few words that fit on a lock screen."""
    i, v, s, d = a["i"], a["video"], a["snap"], a["decision"]
    here = phone.app_link(f"ipo/{i['_id']}")
    buttons = ([("Open IPO", here)] if here else []) + ([("Watch his video", v["url"])] if v else []) + [("Open NSE", phone.NSE_PAGE)]
    click = here or phone.NSE_PAGE
    demand = f"QIB {s['qib'] or 0:.1f}x, big HNI {s['big_hni'] or 0:.1f}x." if s else "No bids yet."
    gmp = f" Grey market {a['gmp']['pct']:+.0f}%." if a["gmp"] else ""
    if kind in ("research", "update"):
        return dict(text=f"Closes {lifecycle.day(i['end'])}.{gmp}", tags=["tv"] if v else [], buttons=buttons, click=here or buttons[0][1])
    last_day = i["end"] == now().date().isoformat()
    if d["verdict"] == "APPLY" and last_day:
        o = d["option"]
        text = (f"{o['shares_bid']:,} shares at ₹{i['price_high']:g}, about ₹{o['amount'] / 1e5:.1f} lakh, before {a['cutoff']}. "
                f"Chance about {o['odds'] * 100:.0f}%. {demand}{gmp} " + ". ".join(d["reasons"][1:]))
        return dict(text=text, priority=5, tags=["white_check_mark"], buttons=buttons, click=click)
    if not last_day:
        return dict(text=f"{demand}{gmp} You can apply now, but HNI bids can't be withdrawn, and waiting doesn't lower your chances. "
                         f"The decision comes on {lifecycle.day(i['end'])} at {a['decision_time']}.",
                    priority=4, tags=["chart_with_upwards_trend"], buttons=buttons, click=click)
    text = f"{demand}{gmp} " + ". ".join(d["reasons"])
    level, tag = {"NO DATA": (5, "warning"), "WAIT": (4, "hourglass")}.get(d["verdict"], (3, "no_entry_sign"))
    return dict(text=text, priority=level, tags=[tag], buttons=buttons, click=click)


def research_alerts(db, note: str = "") -> str:
    sent, t, cfg = 0, now(), get_settings(db)
    if not 7 <= t.hour < 23:
        return "quiet hours"
    today, bare = t.date().isoformat(), []
    for i in live_issues(db):
        sym, start, end = i["_id"], i["start"], i["end"]
        if (date.fromisoformat(start) - t.date()).days > 4 or (i.get("mine") or {}).get("status") == "skipped":
            continue
        a = assess(db, i, "research") | {"note": note}
        opened = today > start or (today == start and t.time() >= hhmm("10:30"))
        ai = a["ai"]
        score = (("no score yet" if a["card"]["score"] is None else f"{a['card']['score']}/100") if ai else
                 "Anant Ladha's video is out" if a["video"] else "no video from Anant Ladha yet")
        if not alerts.already_sent(db, sym, "research"):
            if opened or (today < start and a["video"] and (a["rhp"] or not ai)):
                ics = alerts.calendar_invite(f"{sym}-{end}", f"Decide: {i['name']} IPO closes today",
                                             datetime.combine(date.fromisoformat(end), hhmm(cfg.decision_time), IST),
                                             f"Check the IPO tracker and NSE subscription. Bank cut-off {a['cutoff']}.")
                no_news = not ai and not a["video"]         # nothing to say yet: goes into one combined message
                sent += alerts.send(db, sym, "research", f"{i['name']} IPO: {score}", "ipo.html", a, ics,
                                    push=push_version(a, "research"), quiet=no_news)
                if no_news and start == today:
                    bare.append(i)
            continue
        had = db.alerts.find_one({"_id": f"{sym}:research"})["meta"]
        names = {"video": "Anant Ladha's video"} | ({"anchor": "the anchor list"} if ai else {})
        late, waiting = [k for k in names if a[k] and not had.get(k)], [k for k in names if not a[k]]
        if late and (not waiting or today > start or (today == start and t.hour >= 18)):
            a["note"] = "Update: now includes " + " and ".join(names[k] for k in late)
            sent += alerts.send(db, sym, "update", f"Update: {i['name']} IPO{' now ' if ai else ': '}{score}", "ipo.html", a,
                                push=push_version(a, "update"))
    if bare:
        names = ", ".join(i["name"].removesuffix(" Limited") for i in bare)
        sent += alerts.send(db, "_", f"opened-{today}", f"{len(bare)} IPO{'s' if len(bare) > 1 else ''} opened today", "note.html",
                            {"lines": [f"{names}.", "No video from Anant Ladha yet. You will be told when one appears."]})
    return f"{sent} sent"


def demand_alerts(db, note: str = "") -> str:
    sent, t, cfg = 0, now(), get_settings(db)
    today = t.date().isoformat()
    for i in db.issues.find({"start": {"$lte": today}, "end": {"$gte": today}}):
        sym, closing = i["_id"], i["end"] == today
        if (i.get("mine") or {}).get("status") in ("skipped", "applied"):
            continue
        hit = crossed(latest_snapshot(db, sym), cfg) and not alerts.already_sent(db, sym, "10x")
        due = (closing and hhmm(cfg.decision_time) <= t.time() <= hhmm("17:00") and not alerts.already_sent(db, sym, "decision"))
        if not (hit or due):
            continue
        a = assess(db, i, "final") | {"note": note, "closing": closing, "past_cutoff": closing and t.time() > hhmm(cfg.bank_cutoff)}
        d = a["decision"]
        if due:
            db.issues.update_one({"_id": sym}, {"$set": {"decision": {"verdict": d["verdict"], "reasons": d["reasons"], "gain": a["gain"],
                                                                      "score": a["meta"]["score"], "ts": t.isoformat()}}})
            sent += alerts.send(db, sym, "decision", f"{d['headline']}: {i['name']} closes today", "ipo.html", a, push=push_version(a, "decision"))
        if hit and due and closing:
            alerts.send(db, sym, "10x", f"Demand rule crossed: {i['name']}", "ipo.html", a, quiet=True)     # the decision just said so
        elif hit:
            rule = f"QIB {cfg.trigger_qib:g}x and big HNI {cfg.trigger_big_hni:g}x"
            tail = d["headline"] if closing else "wait for the last day"
            sent += alerts.send(db, sym, "10x", f"{rule} crossed: {i['name']} ({tail})", "ipo.html", a, push=push_version(a, "10x"))
    return f"{sent} sent"


def digest_lines(db, a: dict, today: str) -> list[str]:
    """Tonight's facts on one IPO, in plain sentences."""
    i, s, out = a["i"], a["snap"], []
    if s:
        before = db.snapshots.find_one({"symbol": i["_id"], "ts": {"$lt": today}}, sort=[("ts", DESCENDING)])
        def part(name, key):
            v = s[key] or 0
            rise = f" (yesterday {before[key] or 0:.1f}x)" if before and s["ts"] >= today else ""
            return f"{name} {v:.1f}x{rise}"
        out.append(f"{part('QIB', 'qib')}, {part('big HNI', 'big_hni')}.")
    else:
        out.append(f"Bidding opens {lifecycle.day(i['start'])}.")
    if a["gmp"]:
        was = f", was {a['gmp_before']:+.0f}%" if a["gmp_before"] is not None and round(a["gmp_before"]) != round(a["gmp"]["pct"]) else ""
        out.append(f"Grey market {a['gmp']['pct']:+.0f}%{was}.")
    if a["crossed"]:
        out.append("Already past your demand rule. You can apply now, but HNI bids can't be withdrawn, and waiting doesn't lower your chances.")
    return out


def digest(db) -> str:
    """Nightly: where each IPO he has covered stands, and the money to keep ready."""
    cfg, t = get_settings(db), now()
    today = t.date().isoformat()
    if not cfg.digest_on or alerts.already_sent(db, "_", f"digest-{today}"):
        return "nothing to send"
    try:
        update_gmp(db)
    except SourceError as e:
        log.warning("gmp before digest: %s", e)
    rows = []
    for i in live_issues(db):
        if i["end"] <= today and t.time() > hhmm("17:00"):
            continue            # bidding is over
        if (i.get("mine") or {}).get("status") in ("applied", "skipped"):
            continue
        a = assess(db, i)
        if a["video"] and (a["video"]["stance"] != "negative"):
            rows.append(a)
    if not rows:
        return "no IPOs with a video are open"
    rows.sort(key=lambda a: (a["i"]["end"], a["i"]["name"]))
    items = [dict(name=a["i"]["name"].removesuffix(" Limited"), lines=digest_lines(db, a, today), funds=a["funds"],
                  when=f"{lifecycle.day(a['i']['end'])}, {a['decision_time']}", crossed=a["crossed"],
                  video=a["video"]["url"], link=phone.app_link(f"ipo/{a['i']['_id']}")) for a in rows]
    money = [f"{x['name']}: ₹{x['funds'] / 1e5:.1f} lakh by {x['when']}." for x in items if x["funds"]]
    # Money blocked for one IPO comes back only after its allotment, so it cannot fund another that closes before that.
    clash = any(b["i"]["end"] <= a["allotment_day"] for a, b in zip(rows, rows[1:]))
    if clash and len(money) > 1:
        money.append(f"These overlap, so applying to all needs ₹{sum(x['funds'] or 0 for x in items) / 1e5:.1f} lakh.")
    strong = [x["name"] for x in items if x["crossed"]]
    title = f"Already past your rule: {', '.join(strong)}" if strong else f"IPO update: {', '.join(x['name'] for x in items)}"
    text = "\n\n".join([f"{x['name']}\n{' '.join(x['lines'])}" for x in items] + ["Keep ready\n" + "\n".join(money)] * bool(money))
    buttons = [("Open app", here)] if (here := phone.app_link()) else []
    buttons += [(f"Video: {x['name']}"[:40], x["video"]) for x in items]
    alerts.send(db, "_", f"digest-{today}", title, "digest.html", {"items": items, "money": money}, push=dict(
        text=text, priority=4 if strong else 3, tags=["fire" if strong else "moon"], buttons=buttons, click=here or items[0]["video"]))
    return f"sent for {len(items)}"


def follow_up(db) -> str:
    """Missed-check warnings, allotment and listing reminders, and results against the prediction."""
    t, done = now(), []
    today, recent = t.date().isoformat(), (t.date() - timedelta(days=20)).isoformat()
    for i in db.issues.find({"end": {"$lte": today, "$gte": recent}, "result": None}):
        sym, mine, dec = i["_id"], i.get("mine") or {}, i.get("decision")
        over = i["end"] < today or t.time() > hhmm("17:00")
        if over and not dec and mine.get("status") not in ("skipped", "applied", "allotted", "not_allotted") \
                and alerts.already_sent(db, sym, "research") and db.alerts.find_one({"_id": f"{sym}:research"})["ts"][:10] <= i["end"]:
            alerts.send(db, sym, "missed", f"Missed: no last-day check for {i['name']}", "note.html", {"lines": [
                "The app was not running or was offline during the last-day window."]},
                push={"priority": 5, "tags": ["warning"]})
        end = date.fromisoformat(i["end"])
        allot, listing = add_trading_days(db, end, 1), add_trading_days(db, end, 3)
        if mine.get("status") == "applied" and allot <= t.date() < listing and t.hour >= 18:
            alerts.send(db, sym, "allotment", f"Check allotment: {i['name']}", "note.html", {"lines": [
                f"Allotment was expected today. Check with {i.get('registrar') or 'the registrar'}, then record the result in the app."]}, push={"priority": 4})
        if mine.get("status") == "allotted" and listing == t.date() and t.hour < 12:
            alerts.send(db, sym, "listing", f"Expected to list today: {i['name']}", "note.html", {"lines": [
                "New listings normally open at 10:00 AM, after a pre-open session.",
                f"You hold {mine['shares']} shares at ₹{i['price_high']:g}. Follow the exit rule you set."]},
                push={"priority": 5, "tags": ["bell"], "text": f"Normally from 10:00 AM. Issue price ₹{i['price_high']:g}. Follow your exit rule."})
        if listing < t.date() or (listing == t.date() and t.hour >= 19):
            r = next((r for r in nse.past_issues() if r["symbol"] == sym), None)
            listed = r and nse.nse_date(r.get("listingDate"))
            px = (nse.daily_prices(listed) or {}).get(sym) if listed and listed <= t.date() else None
            if not px:
                continue
            g = [(x / i["price_high"] - 1) * 100 for x in px]
            db.issues.update_one({"_id": sym}, {"$set": {"result": dict(date=listed.isoformat(), open=px[0], close=px[1],
                                                                        gain_open=g[0], gain_close=g[1])}})
            said = f"The app said {dec['verdict']}" + (f", expecting {dec['gain']:+.1f}%." if dec.get("gain") is not None else ".") if dec else "The app made no call."
            alerts.send(db, sym, "result", f"Result: {i['name']} opened {g[0]:+.1f}%", "note.html", {"lines": [
                f"Opened ₹{px[0]:g} ({g[0]:+.1f}%), closed ₹{px[1]:g} ({g[1]:+.1f}%).", said]})
            done.append(sym)
    return f"results for {', '.join(done)}" if done else "nothing new"


def update_history(db) -> str:
    n = backtest.collect(db, log=log.info)
    r = backtest.report(db)
    return f"{n} new, {r['train'] + r['test']} usable past IPOs"


# ---------- scheduling ----------

JOBS = {  # name: (function, queue). The slow queue may wait on AI; the fast one never does.
    "discover": (discover, "fast"), "gmp": (update_gmp, "fast"), "watch": (watch, "fast"),
    "demand_alerts": (demand_alerts, "fast"), "safety_net": (phone.safety_net, "fast"), "follow_up": (follow_up, "fast"),
    "digest": (digest, "fast"),
    "videos": (update_videos, "slow"), "research": (research, "slow"), "research_alerts": (research_alerts, "slow"),
    "history": (update_history, "slow"),
}


def minutes_since(db, job: str, field: str = "last_ok") -> float:
    r = db.runs.find_one({"_id": job})
    return (now() - datetime.fromisoformat(r[field])).total_seconds() / 60 if r and r.get(field) else 1e9


def due_jobs(db) -> list[str]:
    """Based on when each job last succeeded, so work missed while the Mac slept is caught up on waking."""
    t = now()
    today = t.date().isoformat()

    def stale(job, minutes):      # back off for 5 minutes after a failure
        return minutes_since(db, job) > minutes and minutes_since(db, job, "ts") > min(5, minutes)

    def slot(job, *times):
        passed = [datetime.combine(t.date(), hhmm(s), IST) for s in times if t.time() >= hhmm(s)]
        return stale(job, (t - passed[-1]).total_seconds() / 60 if passed else 1440)

    live = live_issues(db)
    opened = [i for i in live if i["start"] <= today]
    last_day = any(i["end"] == today for i in opened)
    market = trading_day(db, t.date()) and hhmm("10:00") <= t.time() <= hhmm("17:10")
    out = []
    if slot("discover", "08:00", "20:00"):
        out.append("discover")
    if opened and ((market and stale("watch", 9 if last_day and t.hour >= 13 else 28))
                   or (t.time() >= hhmm("19:15") and slot("watch", "19:15"))):
        out.append("watch")
    if market and opened and stale("demand_alerts", 2):
        out.append("demand_alerts")
    if phone.is_on(db) and stale("safety_net", 20 if not last_day else 2):
        out.append("safety_net")
    if live and stale("gmp", 115 if last_day else 235):
        out.append("gmp")
    if 7 <= t.hour < 23:
        out += [j for j, m, need in (("videos", 55, True), ("research", 55, live), ("research_alerts", 10, live), ("follow_up", 55, True))
                if need and stale(j, m)]
    cfg = get_settings(db)
    if cfg.digest_on and live and t.time() >= hhmm(cfg.digest_time) and stale("digest", (t - datetime.combine(
            t.date(), hhmm(cfg.digest_time), IST)).total_seconds() / 60):
        out.append("digest")        # late is fine until midnight; the next night starts afresh
    if slot("history", "21:30"):
        out.append("history")
    return out


def run_job(db, name: str) -> str:
    """Run one job with a lock, recording the outcome for the Health page."""
    t = now()
    db.runs.update_one({"_id": name}, {"$setOnInsert": {"running": None}}, upsert=True)
    free = {"_id": name, "$or": [{"running": None}, {"running": {"$lt": (t - timedelta(minutes=30)).isoformat()}}]}
    if not db.runs.find_one_and_update(free, {"$set": {"running": t.isoformat()}}):
        return "already running"
    ok, msg = True, ""
    try:
        fn = JOBS[name][0]
        if name in ("demand_alerts", "research_alerts"):
            late = get_meta(db, "gap_note") or {}
            msg = fn(db, late["text"] if late.get("until", "") > t.isoformat() else "")
        else:
            msg = fn(db)
        return msg
    except Exception as e:
        ok, msg = False, f"{type(e).__name__}: {str(e)[:300]}"
        log.exception("%s failed", name)
        return msg
    finally:
        end = now()
        db.runs.update_one({"_id": name}, {"$set": dict(running=None, ts=end.isoformat(), ok=ok, message=msg,
                           seconds=round((end - t).total_seconds(), 1), **({"last_ok": end.isoformat()} if ok else {}))})


def heartbeat(db) -> None:
    """Called every minute. After a long gap during bidding hours, alerts carry a lateness note for 20 minutes."""
    gap, t = minutes_since(db, "heartbeat"), now()
    if 40 < gap < 1e8 and hhmm("10:00") <= t.time() <= hhmm("17:10"):
        set_meta(db, "gap_note", {"text": f"The app had not run for {gap / 60:.1f} hours before this, so this may be late.",
                                  "until": (t + timedelta(minutes=20)).isoformat()})
    beat = {"last_ok": t.isoformat(), "ts": t.isoformat(), "ok": True}
    if gap > 3:
        beat["since"] = t.isoformat()       # start of the current unbroken run
    db.runs.update_one({"_id": "heartbeat"}, {"$set": beat}, upsert=True)
    if 10 < gap < 1e8:
        start = t - timedelta(minutes=gap)
        opened, shut = (datetime.combine(t.date(), hhmm(x), IST) for x in ("10:00", "17:00"))
        lost = (min(t, shut) - max(start, opened)).total_seconds() / 60
        if lost > 10 and trading_day(db, t.date()):
            gaps = (get_meta(db, "sleep_gaps") or []) + [{"from": max(start, opened).isoformat(), "to": min(t, shut).isoformat(), "minutes": round(lost)}]
            set_meta(db, "sleep_gaps", gaps[-20:])
