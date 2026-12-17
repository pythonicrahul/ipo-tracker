"""Where an IPO stands and what happens next. Pure functions of stored data and the clock: no AI, no I/O."""
from __future__ import annotations

from datetime import date, datetime

from .config import Settings, get_clock as clock, hhmm

CATEGORY = {"big_hni": "Big HNI", "small_hni": "Small HNI", "retail": "Retail", "shareholder": "Shareholder"}


def day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%a %-d %b")


def stage(i: dict, allot: str, listing: str, now: datetime) -> str:
    today = now.date().isoformat()
    if i.get("result"):
        return "listed"
    if today < i["start"] or (today == i["start"] and now.time() < hhmm("10:00")):
        return "upcoming"
    if today < i["end"]:
        return "open"
    if today == i["end"] and now.time() <= hhmm("17:00"):
        return "last_day"
    if today < allot:
        return "closed"
    return "allotment" if today < listing else "listing"


STAGE_LABEL = {"upcoming": "Opens soon", "open": "Open for bids", "last_day": "Last day", "closed": "Bidding closed",
               "allotment": "Allotment", "listing": "Listing", "listed": "Listed"}


STANCES = ("strong_positive", "positive", "neutral", "cautious", "negative")


def next_action(i: dict, st: str, a: dict, cfg: Settings, now: datetime) -> dict:
    """{owner: you|app|done, text, urgent, buttons}. `you` means the app is waiting on the user."""
    def act(owner, text, *buttons, urgent=False):
        return dict(owner=owner, text=text, urgent=urgent, buttons=list(buttons))

    verdict, funds, allot, listing, video = a["decision"], a["funds"], a["allotment_day"], a["listing_day"], a["video"]
    mine, today = i.get("mine") or {}, now.date().isoformat()
    status = mine.get("status")
    to_watch = bool(video) and not video["stance"] and not (i.get("view") or {}).get("watched")
    keen = ((a["card"]["score"] or 0) >= cfg.min_score) if a["ai"] else bool(video) and video["stance"] in ("positive", "strong_positive")
    decision_at = clock(cfg.decision_time)
    if st == "listed":
        r = i["result"]
        if status == "allotted" and mine.get("shares"):
            gain = (r["open"] - i["price_high"]) * mine["shares"]
            return act("done", f"Opened {r['gain_open']:+.1f}%. Your {mine['shares']} shares were {'up' if gain >= 0 else 'down'} "
                               f"₹{abs(gain):,.0f} at the open, before tax.", "undo")
        return act("done", f"Listed: opened {r['gain_open']:+.1f}%, closed {r['gain_close']:+.1f}%.")
    if status == "skipped":
        return act("done", "You skipped this one.", "undo")
    if status == "not_allotted":
        return act("done", "No shares allotted. Your blocked money should be released.", "undo")
    if status == "allotted":
        if st == "listing":
            return act("you", f"Expected to list {'today' if listing == today else 'on ' + day(listing)}, normally from 10:00 AM. Follow your exit rule.",
                       "undo", urgent=listing == today)
        return act("you", f"Set your exit rule before it lists on {day(listing)}.", "undo")
    if status == "applied":
        if st in ("upcoming", "open", "last_day"):
            return act("app", f"You applied in {CATEGORY[mine['category']]}. Accept the bank mandate if asked, then wait for allotment on {day(allot)}.", "undo")
        if st == "closed":
            return act("app", f"Waiting for allotment, expected {day(allot)}.", "undo")
        return act("you", f"Check your allotment with {i.get('registrar') or 'the registrar'}.", "allotted", "not_allotted", "undo", urgent=True)
    if st == "upcoming":
        opens = "Bidding opens " + ("today at 10:00 AM" if i["start"] == today else day(i["start"])) + "."
        if to_watch:
            return act("you", f"Watch Anant Ladha's video. Skip this IPO if he puts you off. {opens}", "watch", "skip")
        return act("app", opens if video else f"Waiting for Anant Ladha's video. {opens}", "skip")
    if st == "open":
        if a["crossed"] and funds:
            return act("you", f"Already past your demand rule. You can apply now, but HNI bids can't be withdrawn, and waiting until {day(i['end'])} doesn't lower your chances.",
                       *(["watch"] if to_watch else []), "applied", "skip")
        if to_watch:
            return act("you", f"Watch Anant Ladha's video, and skip this IPO if he puts you off. The decision comes on {day(i['end'])} at {decision_at}.", "watch", "applied", "skip")
        if keen and funds:
            return act("you", f"Don't bid yet. Keep ₹{funds / 1e5:.2f} lakh ready for {day(i['end'])}; the decision comes at {decision_at}.", "applied", "skip")
        return act("app", f"Watching demand. The decision comes on {day(i['end'])} at {clock(cfg.decision_time)}.", "applied", "skip")
    if st == "last_day":
        if now.time() < hhmm(cfg.decision_time):
            if to_watch:
                return act("you", f"Watch Anant Ladha's video before the decision at {decision_at} today, and skip this IPO if he puts you off.", "watch", "applied", "skip")
            return act("app", f"Watching demand. The decision comes today at {clock(cfg.decision_time)}.", "applied", "skip")
        late = now.time() > hhmm(cfg.bank_cutoff)
        v = verdict["verdict"]
        if late:
            return act("done", f"Your bank's {clock(cfg.bank_cutoff)} cut-off has passed. Record it if you applied.", "applied", "skip")
        if v == "APPLY":
            o = verdict["option"]
            return act("you", f"Apply in {CATEGORY[o['category']]} before {clock(cfg.bank_cutoff)}: {o['shares_bid']:,} shares at ₹{i['price_high']:g}.",
                       "applied", *(["watch"] if to_watch else []), "skip", urgent=True)
        if v == "WAIT":
            return act("app", f"Waiting for your demand rule until {clock(cfg.bank_cutoff)}. You will be alerted if it crosses.", "applied", "skip")
        if v == "NO DATA":
            return act("you", "Live data is missing. Check NSE yourself before deciding.", "applied", "skip", urgent=True)
        return act("done", f"Skip. {verdict['reasons'][0]}.", "applied")
    return act("done", "Closed, and no application recorded.", "applied")


def apply_user_action(i: dict, action: str, category: str | None, shares: int | None, now: datetime) -> dict | None:
    """Validated change to the user's own record. Returns the new `mine`, or None to clear it."""
    mine = dict(i.get("mine") or {})
    if action == "undo":
        return {"applied": None, "skipped": None, None: None}.get(
            mine.get("status"), mine | {"status": "applied", "shares": None})
    if action == "applied":
        if category not in CATEGORY:
            raise ValueError("choose a category")
        return dict(status="applied", category=category, shares=None, ts=now.isoformat())
    if action == "skip":
        return dict(status="skipped", ts=now.isoformat())
    if action in ("allotted", "not_allotted"):
        if mine.get("status") != "applied":
            raise ValueError("record your application first")
        if action == "allotted" and not (shares and shares > 0):
            raise ValueError("enter how many shares you received")
        return mine | dict(status=action, shares=shares if action == "allotted" else 0, ts=now.isoformat())
    raise ValueError("unknown action")
