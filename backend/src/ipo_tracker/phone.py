"""Phone notifications through ntfy (open source, https://ntfy.sh).

The topic name is the only thing protecting the messages, so it is random, and messages carry public
IPO facts and the verdict, never your holdings.

`safety_net` leaves messages on the ntfy server to be delivered later. The app cancels them when it does
its job in time, so they only reach you when the app was down or offline.
"""
from __future__ import annotations

import json
import os
import secrets
from datetime import date, datetime, timedelta

import httpx

from .config import IST, get_clock as clock, hhmm, now, secret
from .db import get_meta, get_settings, set_meta

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"      # no look-alikes: you may have to type it
NSE_PAGE = "https://www.nseindia.com/market-data/all-upcoming-issues-ipo"
MAX_AHEAD = timedelta(days=2, hours=22)           # ntfy holds messages for up to 3 days


class PhoneError(RuntimeError):
    pass


def app_link(page: str = "") -> str | None:
    """Address of this app, if it can be opened from a phone."""
    host = os.environ.get("APP_HOST", "").split(",")[0].strip()
    return f"https://{host}/app/#/{page}" if host else None


def new_topic() -> str:
    return "ipo-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(4))


def get_config(db) -> dict:
    return get_meta(db, "phone") or {"on": False, "server": "https://ntfy.sh", "topic": None}


def is_on(db) -> bool:
    c = get_config(db)
    return bool(c["on"] and c["topic"])


def _call(method: str, url: str, **kw) -> httpx.Response:
    token = secret("NTFY_TOKEN")       # only needed for a protected topic or your own server
    try:
        r = httpx.request(method, url, timeout=15, headers={"Authorization": f"Bearer {token}"} if token else {}, **kw)
    except httpx.HTTPError as e:
        raise PhoneError(f"could not reach ntfy ({type(e).__name__})") from e
    if r.status_code >= 400 and not (method == "DELETE" and r.status_code == 404):
        raise PhoneError(f"ntfy replied {r.status_code}: {r.text[:120]}")
    return r


def publish(db, title: str, text: str, priority: int = 3, tags: list[str] = (), click: str | None = None,
            buttons: list[tuple[str, str]] = (), at: datetime | None = None, seq: str | None = None) -> None:
    c = get_config(db)
    body = {"topic": c["topic"], "title": title[:200], "message": text[:1500], "priority": priority, "tags": list(tags)}
    if click:
        body["click"] = click
    if buttons:
        body["actions"] = [{"action": "view", "label": label, "url": url} for label, url in buttons[:3]]
    if at:
        body["delay"] = str(int(at.timestamp()))
    if seq:
        body["sequence_id"] = seq
    _call("POST", c["server"], json=body)


def cancel(db, seq: str) -> None:
    c = get_config(db)
    _call("DELETE", f"{c['server']}/{c['topic']}/{seq}")


# ---------- safety net ----------

def on_server(db) -> set[str]:
    """Sequence ids of messages the server is really holding for later."""
    c, t = get_config(db), now().timestamp()
    r = _call("GET", f"{c['server']}/{c['topic']}/json", params={"poll": "1", "scheduled": "1", "since": "all"})
    rows = [json.loads(line) for line in r.text.splitlines() if line.strip()]
    return {m["sequence_id"] for m in rows if m.get("event") == "message" and m.get("sequence_id") and m["time"] > t}


def wanted(db) -> dict[str, dict]:
    """The warnings that should be waiting on the server right now: {sequence id: {at, title, text, ...}}."""
    cfg, t, out = get_settings(db), now(), {}
    beat = db.runs.find_one({"_id": "heartbeat"}) or {}
    steady = bool(beat.get("since")) and t - datetime.fromisoformat(beat["since"]) >= timedelta(minutes=30)
    groups: dict[str, list] = {}
    for i in db.issues.find({"end": {"$gte": t.date().isoformat()}}).sort("_id", 1):
        if (i.get("mine") or {}).get("status") not in ("applied", "skipped"):
            groups.setdefault(i["end"], []).append(i)
    for end, issues in groups.items():
        on = lambda value, minutes: datetime.combine(date.fromisoformat(end), hhmm(value), IST) + timedelta(minutes=minutes)
        key = end.replace("-", "")

        def sent(i, kind):
            a = db.alerts.find_one({"_id": f"{i['_id']}:{kind}"}, {"phone": 1})
            return bool(a) and a.get("phone") != "failed"

        def add(kind, at, group, title, text, alive_is_enough):
            if not group or at <= t + timedelta(seconds=30) or at - t > MAX_AHEAD:
                return
            if alive_is_enough and steady and at - t <= timedelta(minutes=5):
                return      # the app has been running without a break, so there is nothing to warn about
            names = ", ".join(i["name"].removesuffix(" Limited") for i in group)
            out[f"{kind}-{key}"] = dict(at=at.isoformat(), title=title, text=text.format(names=names))

        undecided = [i for i in issues if not sent(i, "decision")]
        waiting = [i for i in issues if sent(i, "decision") and (i.get("decision") or {}).get("category") != "big_hni"
                   and not sent(i, "10x")]
        rule = f"QIB {cfg.trigger_qib:g}x, big HNI {cfg.trigger_big_hni:g}x and grey market {cfg.trigger_gmp:g}%"
        add("wake", on(cfg.decision_time, -20), undecided, "IPO tracker looks offline",
            "The decision on {names} is due at " + clock(cfg.decision_time) + ". Check that the app is running.", True)
        add("check", on(cfg.decision_time, 12), undecided, "No IPO decision was made",
            "The app seems to be offline. Closing today: {names}. For a big HNI bid you need " + rule
            + ". Check before " + clock(cfg.bank_cutoff) + ".", False)
        add("final", on(cfg.bank_cutoff, -25), waiting, "Last look before your bank closes",
            "The app seems to be offline, so later demand was not checked. Look at {names} on NSE: your rule is " + rule + ".", True)
    return out


def safety_net(db) -> str:
    """Make the server match `wanted`: add what is new or changed, cancel what is no longer needed."""
    if not is_on(db):
        return "phone alerts are off"
    t, have, want = now().isoformat(), get_meta(db, "safety") or {}, wanted(db)
    have = {k: v for k, v in have.items() if v["at"] > t}      # already delivered
    if have:
        held = on_server(db)
        have = {k: v for k, v in have.items() if k in held}     # add again anything the server lost
    for seq in [k for k in have if k not in want]:
        cancel(db, seq)
        del have[seq]
        set_meta(db, "safety", have)
    for seq, m in want.items():
        if have.get(seq) != m:
            publish(db, m["title"], m["text"], priority=5, tags=["warning"], click=NSE_PAGE,
                    buttons=[("Open NSE", NSE_PAGE)], at=datetime.fromisoformat(m["at"]), seq=seq)
            have[seq] = m
            set_meta(db, "safety", have)
    set_meta(db, "safety", have)
    return f"{len(have)} warnings on standby"


def configure(db, on: bool, server: str, fresh_topic: bool = False) -> dict:
    old = get_config(db)
    if is_on(db) and (not on or fresh_topic or server != old["server"]):
        for seq in get_meta(db, "safety") or {}:
            try:
                cancel(db, seq)
            except PhoneError:
                pass            # the old topic is being abandoned anyway
        set_meta(db, "safety", {})
    topic = new_topic() if fresh_topic or not old["topic"] else old["topic"]
    new = {"on": on, "server": server.rstrip("/"), "topic": topic}
    set_meta(db, "phone", new)
    return new
