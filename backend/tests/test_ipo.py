import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

import mongomock

from ipo_tracker import alerts, allotment, auth, db as dbm, lifecycle, phone, pipeline, scoring
from ipo_tracker.analysis import extract
from ipo_tracker.config import IST, Settings
from ipo_tracker.llm import providers
from ipo_tracker.sources import http, nse, web, youtube

F = Path(__file__).parent / "fixtures"
load = lambda n: json.loads((F / n).read_text())
NOW = datetime(2026, 12, 21, 14, 35, tzinfo=IST)
KEYS = ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "ALERT_TO", "NTFY_TOKEN", "APP_PASSWORD", "APP_HOST", "SESSION_SECRET")


@pytest.fixture
def at(monkeypatch):
    def set_time(t):
        for m in (pipeline, alerts, dbm, providers, phone):
            monkeypatch.setattr(m, "now", lambda: t)
    set_time(NOW)
    return set_time


@pytest.fixture
def con(monkeypatch, at):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    d = mongomock.MongoClient().ipo
    d.issues.insert_one(dict(_id="CARLINDIA", name="Carlsberg India Limited", start="2026-12-17", end="2026-12-21",
                             price_low=404, price_high=425, lot=35, urls={}, registrar="KFin"))
    return d


@pytest.fixture
def mailbox(monkeypatch, con):
    sent = []

    class SMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m)
    monkeypatch.setenv("GMAIL_ADDRESS", "a@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    monkeypatch.setenv("ALERT_TO", "b@example.com")
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", SMTP)
    return sent


def ai_on(con, **k):
    dbm.set_meta(con, "settings", Settings(ai_enabled=True, **k).model_dump())


def add_video(con, title="Carlsberg India IPO review", vid="abcdefghijk"):
    con.videos.insert_one(dict(_id=vid, title=title, published="2026-12-16T13:45:06+00:00", status="fetched", tries=0, views=[],
                               segments=[[0, "x"]], matched=["CARLINDIA"], moments=[dict(label="Negatives", t=78, quote="q")]))


@pytest.fixture
def ntfy(con, monkeypatch):
    """Records every request to ntfy. Put an exception in `ntfy.fail` to simulate an outage."""
    class Calls(list):
        fail = None
    calls, held, dumps = Calls(), {}, json.dumps
    calls.held = held

    def request(method, url, json=None, **k):
        if calls.fail:
            raise calls.fail
        if method == "GET":
            return httpx.Response(200, text="\n".join(held.values()))
        calls.append((method, url, json))
        if method == "DELETE":
            held.pop(url.rsplit("/", 1)[1], None)
        elif "delay" in json:
            held[json["sequence_id"]] = dumps({"event": "message", "sequence_id": json["sequence_id"], "time": int(json["delay"])})
        return httpx.Response(200, json={})
    monkeypatch.setattr(phone.httpx, "request", request)
    phone.configure(con, True, "https://ntfy.sh")
    return calls


def snap(con, qib, big, minutes_old=10, ts=NOW):
    con.snapshots.insert_one(dict(symbol="CARLINDIA", ts=ts.isoformat(), qib=qib, hni=big, big_hni=big, small_hni=big,
                                  retail=3.0, total=5.0, source_time=(NOW - timedelta(minutes=minutes_old)).isoformat()))


def kinds(con):
    return sorted(a["kind"] for a in con.alerts.find())


# --- parsing real NSE / web responses

def test_only_mainboard_equity_survives():
    raw = load("current.json") + load("upcoming.json")
    got = {i["symbol"] for i in nse.parse_issues(raw)}
    assert {"SILLVERTON", "CARLINDIA", "ANJALILAB"} <= got
    assert not got & {r["symbol"] for r in raw if r["series"] in ("SME", "InvIT", "REIT")}


def test_detail_and_consolidated_subscription():
    d = nse.parse_detail(load("detail.json"))
    assert d["lot"] == 208 and d["urls"]["anchor"].endswith("ANCHOR_SILLVERTON.zip")
    s = nse.parse_subscription(load("atomberg.json"))
    assert s["qib"] == pytest.approx(143.61, abs=.1) and s["big_hni"] == pytest.approx(160.68, abs=.1)
    assert s["source_time"] == "2026-12-15T19:00:00+05:30"
    assert nse.parse_subscription({"dataList": None}) is None


def test_gmp_and_name_matching():
    g = {r["name"]: r for r in web.parse_gmp((F / "gmp.html").read_text())}
    assert g["Sillverton Industries"]["pct"] == 13.89
    assert g["Carlsberg India"]["pct"] == 23.76                # only in the embedded data
    assert g["Supreet Chemicals"]["pct"] is None                        # 0 before any quote
    assert web.same_company("Sillverton Industries", "Sillverton Industries Limited")
    assert web.same_company("Carlsberg", "Carlsberg India Limited")
    assert not web.same_company("Anjali Labtech", "Anjali Foods Limited")
    assert not web.same_company("India", "Carlsberg India Limited")


def test_captions_and_title_filter():
    seg = youtube.parse_captions((F / "captions.json3").read_text())
    assert sum(len(t) for _, t in seg) > 5000 and seg[1][0] >= 15
    m = youtube.key_moments(seg)
    assert {"Listing gain talk", "Negatives", "Positives"} <= {x["label"] for x in m}
    assert any(x["label"] == "Listing gain talk" and "20%" in x["quote"] for x in m)
    assert youtube.is_ipo_title("Oyo IPO - Mauka ya dhokha?") and not youtube.is_ipo_title("US is in mess!")


def test_unexpected_hosts_are_refused():
    with pytest.raises(http.SourceError):
        http._check_host(httpx.Request("GET", "https://nseindia.com.evil.example/x"))


# --- allotment maths

@pytest.mark.parametrize("times,odds", [(1, 1), (2, 1), (10, .48), (100, .048)])
def test_big_hni_odds(times, odds):
    o = allotment.evaluate("big_hni", times, 127, 118, 20, 20.8, -15)
    assert o.amount > 1_000_000 and o.amount < 1_020_000
    assert o.odds == pytest.approx(odds, rel=.02)


def test_small_hni_is_just_over_two_lakh_and_losses_not_tax_reduced():
    o = allotment.evaluate("small_hni", 10, 425, 35, -10, 20.8, -15)
    assert 200_000 < o.amount < 216_000 and o.odds == pytest.approx(.1)
    assert o.profit_if_allotted == pytest.approx(-.1 * o.amount)


@pytest.mark.parametrize("price,lot,times,bid,minimum,actual", [
    (330, 45, 14.47, 3060, 630, 44 / 123),      # published basis-of-allotment notices on nsearchives, 2026
    (140, 107, 38.98515, 7169, 1498, 103 / 813),
    (146, 102, 61.327, 6936, 1428, 7 / 85)])
def test_formula_matches_published_allotments(price, lot, times, bid, minimum, actual):
    o = allotment.evaluate("big_hni", times, price, lot, 10, 0, -10)
    assert (o.shares_bid, o.shares_if_allotted) == (bid, minimum)
    assert actual * .9 < o.odds <= actual        # close, and never optimistic


# --- scoring

def test_missing_inputs_lower_completeness_not_score():
    w = {"gmp": 50, "anchor": 50}
    c = scoring.combine({"gmp": .8, "anchor": None}, w, [])
    assert c["score"] == 80 and c["completeness"] == 50
    assert scoring.combine({"gmp": .9, "anchor": .9}, w, ["x"])["score"] == 45
    assert scoring.combine({"gmp": .8}, {"gmp": 10, "anchor": 90}, [])["score"] is None
    assert scoring.combine({}, w, [])["score"] is None


def test_video_rank_and_stance():
    v = dict(stance="cautious", rank=4, ranked_out_of=4)
    assert scoring.video_score(v) < scoring.video_score(v | {"rank": 1}) < 0.75


# --- decisions and alerts

def good(con):
    """Inputs strong enough to clear the score rules."""
    con.gmp.insert_one(dict(symbol="CARLINDIA", ts=NOW.isoformat(), premium=90, pct=21, source_updated=""))
    dbm.put_fact(con, "CARLINDIA", "anchor", {"investors": [
        {"name": f"MF{i}", "kind": "domestic_mutual_fund", "percent_of_anchor_book": 10} for i in range(10)]})


def verdict(con):
    return pipeline.assess(con, con.issues.find_one())["decision"]


def test_verdicts(con):
    assert verdict(con)["verdict"] == "NO DATA"
    good(con)
    snap(con, 60, 30)
    v = verdict(con)
    assert v["verdict"] == "APPLY" and v["option"]["category"] == "big_hni"


def test_below_ten_x_waits_and_stale_data_gives_no_advice(con):
    good(con)
    snap(con, 60, 9.9)
    assert verdict(con)["verdict"] == "WAIT"
    snap(con, 60, 30, minutes_old=200, ts=NOW + timedelta(seconds=1))
    assert verdict(con)["verdict"] == "NO DATA"


def test_changing_the_rule_changes_the_verdict(con):
    good(con)
    snap(con, 60, 9.9)
    dbm.set_meta(con, "settings", Settings(trigger_big_hni=5).model_dump())
    assert verdict(con)["verdict"] == "APPLY"


def test_both_must_cross_and_each_email_goes_once(con, mailbox):
    good(con)
    snap(con, 60, 5)
    pipeline.demand_alerts(con)
    assert kinds(con) == ["decision"] and len(mailbox) == 1
    snap(con, 60, 11, ts=NOW + timedelta(minutes=1))
    pipeline.demand_alerts(con)
    pipeline.demand_alerts(con)
    assert kinds(con) == ["10x", "decision"] and len(mailbox) == 2
    assert "crossed" in mailbox[1]["Subject"] and mailbox[0]["To"] == "b@example.com"


def test_failed_email_is_kept_in_app_and_retried(con, mailbox, monkeypatch):
    good(con)
    snap(con, 60, 5)
    class Broken:
        def __init__(self, *a, **k): raise OSError("down")
    real = alerts.smtplib.SMTP_SSL
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", Broken)
    pipeline.demand_alerts(con)
    assert con.alerts.find_one()["email"] == "failed"
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", real)
    pipeline.demand_alerts(con)
    assert con.alerts.find_one()["email"] == "sent" and len(mailbox) == 1


def test_turning_a_channel_on_does_not_resend_old_alerts(con, ntfy):
    good(con)
    snap(con, 60, 5)
    phone.configure(con, False, "https://ntfy.sh")
    pipeline.demand_alerts(con)
    assert con.alerts.find_one()["phone"] == "off"
    phone.configure(con, True, "https://ntfy.sh")
    pipeline.demand_alerts(con)
    assert not [c for c in ntfy if c[0] == "POST"]


def test_no_alerts_after_you_applied_or_skipped(con):
    good(con)
    snap(con, 60, 30)
    con.issues.update_one({}, {"$set": {"mine": {"status": "applied", "category": "big_hni"}}})
    pipeline.demand_alerts(con)
    assert kinds(con) == []


def test_untrusted_text_is_escaped(con, mailbox):
    good(con)
    con.issues.update_one({}, {"$set": {"name": "<img src=x> Ltd"}})
    snap(con, 60, 30)
    pipeline.demand_alerts(con)
    html = mailbox[0].get_body(("html",)).get_content()
    assert "<img" not in html and "&lt;img" in html


def test_trading_days_skip_holiday_and_weekend(con):
    dbm.set_meta(con, "holidays", ["2026-12-25"])
    d = datetime(2026, 12, 23).date()
    assert pipeline.add_trading_days(con, d, 2).isoformat() == "2026-12-28"


def test_invite_and_rupees():
    ics = alerts.calendar_invite("x", "A; b, c", NOW, "line1\nline2")
    assert "DTSTART:20261221T090500Z" in ics and r"A\; b\, c" in ics
    assert alerts.rupees(1004062) == "₹10,04,062" and alerts.rupees(-950) == "-₹950"


# --- lifecycle: status and next action

def step(con, t):
    i = con.issues.find_one()
    a = pipeline.assess(con, i)
    st = lifecycle.stage(i, a["allotment_day"], a["listing_day"], t)
    return st, lifecycle.next_action(i, st, a, dbm.get_settings(con), t)


def test_lifecycle_from_open_to_listed(con, at):
    good(con)
    ai_on(con)
    snap(con, 60, 30)
    def go(day, h, m=0):
        t = datetime(2026, 12, day, h, m, tzinfo=IST)
        at(t)
        return step(con, t)

    def user(action, **k):
        i = con.issues.find_one()
        con.issues.update_one({}, {"$set": {"mine": lifecycle.apply_user_action(i, action, k.get("category"), k.get("shares"), NOW)}})
    assert go(16, 12)[0] == "upcoming"
    assert go(18, 12)[0] == "open"
    assert go(21, 11)[1]["owner"] == "app"
    st, n = go(21, 14, 35)
    assert st == "last_day" and n["owner"] == "you" and n["urgent"] and "Big HNI" in n["text"]
    assert "cut-off has passed" in go(21, 16, 10)[1]["text"]
    user("applied", category="big_hni")
    assert go(21, 18)[0] == "closed"
    st, n = go(22, 10)
    assert st == "allotment" and "allotted" in n["buttons"]
    user("allotted", shares=490)
    assert go(24, 9)[1]["urgent"]
    con.issues.update_one({}, {"$set": {"result": dict(open=500, close=510, gain_open=17.6, gain_close=20)}})
    st, n = go(25, 9)
    assert st == "listed" and "36,750" in n["text"]


def test_invalid_user_actions_are_refused():
    for args in (("applied", None, None), ("allotted", None, 5), ("nonsense", None, None)):
        with pytest.raises(ValueError):
            lifecycle.apply_user_action({}, *args, NOW)


# --- reading documents: code checks the model

RAW = dict(business="b", sector="s", issue_unit="million", fresh_issue_amount=2558, offer_for_sale_amount=None, fresh_issue_shares=None,
           offer_for_sale_shares=23500000, financial_unit="lakh", years=["2024", "2025", "2026"], revenue=[10000.5, 12000, 99999],
           profit_after_tax=[500, 700, 900], operating_cash_flow=[None, None, -50], debt_to_equity=.8, issue_pe=None,
           latest_diluted_eps=3.2, peers=[dict(name="P", pe=30.5), dict(name="Q", pe=12)], use_of_proceeds="u",
           litigation="none_or_minor", auditor_qualification=False, shareholder_quota=False, shareholder_quota_terms=None,
           positives=[], risks=[])
TEXT = "2,558 million; 23,500,000 shares; 10,000.50 12,000 500 700 900 (50) D/E 0.80 EPS 3.20 P/E 30.50"


def test_invented_numbers_are_dropped_and_units_converted():
    f = extract.normalise_rhp(RAW, TEXT, 72)
    assert f["fresh_issue_cr"] == 255.8 and f["offer_for_sale_cr"] == 169.2
    assert f["revenue_cr"] == [100.0, 120.0, None]          # 99999 is not in the document
    assert f["operating_cash_flow_cr"][-1] == -.5
    assert f["peers"][1]["pe"] is None and set(f["dropped"]) == {"revenue", "Q P/E"}
    assert 0 <= scoring.fundamentals_score(f) <= 1


def test_symbol_matching_prefers_names_over_the_model():
    c = [dict(_id="CARLINDIA", name="Carlsberg India Limited"), dict(_id="FIBE", name="Social Worth Technologies Limited")]
    assert pipeline.match_symbol(dict(name="Carlsberg", symbol="FIBE"), c) == "CARLINDIA"
    assert pipeline.match_symbol(dict(name="Fibe", symbol="FIBE"), c) == "FIBE"
    assert pipeline.match_symbol(dict(name="Fibe", symbol="MADEUP"), c) is None


# --- AI providers

def test_no_key_and_budget_are_reported(con, monkeypatch):
    with pytest.raises(providers.Unavailable, match="switched off"):
        providers.check_ready(con, "news")
    ai_on(con)
    with pytest.raises(providers.Unavailable, match="not set"):
        providers.check_ready(con, "news")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    con.llm_calls.insert_one(dict(ts=NOW.isoformat(), usd=999))
    with pytest.raises(providers.Unavailable, match="budget"):
        providers.check_ready(con, "news")


ROUTER = {"day": "2026-12-21", "models": [dict(id="x/cheap", name="Cheap", context=1, usd_in=1, usd_out=2, params=["temperature", "seed"], pdf=False)]}


def test_openrouter_call_is_strict_cached_and_costed(con, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    dbm.set_meta(con, "openrouter_models", ROUTER)
    ai_on(con, models={"news": {"provider": "openrouter", "model": "x/cheap"}})
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append(json)
        return httpx.Response(200, json={"usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": .002}, "choices": [
            {"finish_reason": "stop", "message": {"content": '{"sentiment":"mixed","key_points":[],"serious_concern":null}'}}]})
    monkeypatch.setattr(providers.httpx, "post", post)
    for _ in range(2):
        assert providers.ask(con, "news", extract.NewsFacts, "s", "t")["sentiment"] == "mixed"
    assert len(calls) == 1 and providers.spent_this_month(con) == .002
    b = calls[0]
    assert b["temperature"] == 0 and b["provider"]["require_parameters"] and b["response_format"]["json_schema"]["strict"]
    pdf = providers.openrouter_body(ROUTER["models"][0], "s", "t", [b"%PDF"], extract.AnchorFacts)
    assert pdf["plugins"][0]["pdf"]["engine"] == "mistral-ocr"


def test_bad_json_from_a_model_is_rejected_but_costed(con, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    dbm.set_meta(con, "openrouter_models", ROUTER)
    ai_on(con, models={"news": {"provider": "openrouter", "model": "x/cheap"}})
    monkeypatch.setattr(providers.httpx, "post", lambda *a, **k: httpx.Response(200, json={
        "usage": {"cost": .01}, "choices": [{"finish_reason": "stop", "message": {"content": '{"sentiment":"great"}'}}]}))
    with pytest.raises(providers.Unavailable):
        providers.ask(con, "news", extract.NewsFacts, "s", "t")
    assert providers.spent_this_month(con) == .01


def test_schemas_are_strict():
    def walk(n):
        if isinstance(n, dict):
            if n.get("type") == "object":
                assert n["additionalProperties"] is False and set(n["required"]) == set(n["properties"])
            [walk(v) for v in n.values()]
        elif isinstance(n, list):
            [walk(v) for v in n]
    for m in (extract.RhpRaw, extract.AnchorFacts, extract.VideoFacts, extract.NewsFacts):
        walk(providers.strict_schema(m))


# --- scheduling

def ok(con, job, minutes):
    ts = (NOW - timedelta(minutes=minutes)).isoformat()
    con.runs.replace_one({"_id": job}, dict(_id=job, ts=ts, last_ok=ts, ok=True, running=None), upsert=True)


def test_due_jobs_on_a_closing_afternoon(con):
    assert {"discover", "watch", "gmp", "videos", "research"} <= set(pipeline.due_jobs(con))
    for j in pipeline.JOBS:
        ok(con, j, 1)
    assert pipeline.due_jobs(con) == []
    ok(con, "watch", 10)
    assert pipeline.due_jobs(con) == ["watch"]


def test_failed_job_backs_off_and_lock_prevents_overlap(con, monkeypatch):
    monkeypatch.setitem(pipeline.JOBS, "watch", (lambda d: 1 / 0, "fast"))
    assert "ZeroDivisionError" in pipeline.run_job(con, "watch")
    assert "watch" not in pipeline.due_jobs(con)
    con.runs.update_one({"_id": "watch"}, {"$set": {"running": NOW.isoformat()}})
    assert pipeline.run_job(con, "watch") == "already running"


def test_bad_settings_are_refused():
    for bad in ({"decision_time": "25:00"}, {"weights_final": {"gmp": 1}}, {"trigger_qib": 0}, {"models": {"rhp": {"model": "a b"}}}):
        with pytest.raises(ValueError):
            Settings(**bad)


# --- API

@pytest.fixture
def client(con, monkeypatch):
    from fastapi.testclient import TestClient
    from ipo_tracker import api
    monkeypatch.setattr(api, "now", lambda: NOW)
    monkeypatch.setattr(api, "enqueue", lambda j: None)
    api.app.dependency_overrides[api.get_db] = lambda: con
    yield TestClient(api.app, base_url="http://localhost")
    api.app.dependency_overrides.clear()


def test_api_views_and_actions(con, client):
    good(con)
    snap(con, 60, 30)
    row = client.get("/api/issues").json()["issues"][0]
    assert row["next"]["owner"] == "you" and row["verdict"] == "APPLY" and row["crossed"]
    assert client.get("/api/issues/CARLINDIA").json()["snapshots"]
    url, hdr = "/api/issues/CARLINDIA/action", {"X-IPO": "1"}
    assert client.post(url, json={"action": "skip"}).status_code == 403          # what another website could send
    assert client.post(url, json={"action": "applied"}, headers=hdr).status_code == 422
    assert "You applied" in client.post(url, json={"action": "applied", "category": "big_hni"}, headers=hdr).json()["text"]
    assert client.get("/api/issues", headers={"host": "evil.example"}).status_code == 400


def test_api_never_returns_secrets(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-very-secret")
    for p in ("health", "settings", "issues", "alerts", "backtest"):
        r = client.get(f"/api/{p}")
        assert r.status_code == 200 and "very-secret" not in r.text


def test_quiet_hours_and_before_ten_am(con, at):
    good(con)
    t = datetime(2026, 12, 18, 1, 20, tzinfo=IST)
    at(t)
    assert pipeline.research_alerts(con) == "quiet hours" and kinds(con) == []
    t = datetime(2026, 12, 17, 9, 0, tzinfo=IST)
    at(t)
    st, n = step(con, t)
    assert st == "upcoming" and "today at 10:00 AM" in n["text"]


def test_odds_are_hidden_until_the_last_day(con, at):
    good(con)
    snap(con, .8, 3)
    assert pipeline.assess(con, con.issues.find_one())["show_odds"]
    at(NOW - timedelta(days=3))
    assert not pipeline.assess(con, con.issues.find_one())["show_odds"]


# --- without AI: his view and demand decide

def test_default_is_no_ai_and_no_model_can_be_called(con, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(providers, "_anthropic", lambda *a: pytest.fail("a model was called"))
    monkeypatch.setattr(pipeline.nse, "nifty_mood", lambda: {"pct_30d": 1})
    monkeypatch.setattr(pipeline.web, "headlines", lambda *a: [dict(title="t", link="https://x", date="")])
    monkeypatch.setattr(pipeline.youtube, "recent_videos", lambda c: [dict(
        video_id="abcdefghijk", title="Carlsberg India IPO Date, Price", published="2026-12-16T13:45:06+00:00")])
    monkeypatch.setattr(pipeline.youtube, "transcript", lambda v: youtube.parse_captions((F / "captions.json3").read_text()))
    assert "1 matched" in pipeline.update_videos(con)
    assert pipeline.research(con) == "headlines for 1 IPOs"
    a = pipeline.assess(con, con.issues.find_one())
    assert a["card"] is None and a["video"]["moments"] and a["video"]["stance"] is None and a["headlines"]
    assert con.llm_calls.count_documents({}) == 0


def test_just_over_10x_is_apply_with_a_warning_not_a_skip(con, monkeypatch):
    monkeypatch.setattr(pipeline.backtest, "calibration", lambda d: {"coef": [-8, 0, 0, 0], "p5_gain": -15})
    snap(con, 10.5, 10.5)
    v = verdict(con)
    assert v["verdict"] == "APPLY" and v["option"]["category"] == "big_hni"
    assert any("Warning" in r for r in v["reasons"])


@pytest.mark.parametrize("stance,expected", [("negative", "SKIP"), ("cautious", "APPLY"), ("positive", "APPLY"), (None, "APPLY")])
def test_his_view_counts(con, stance, expected):
    add_video(con)
    snap(con, 60, 30)
    con.issues.update_one({}, {"$set": {"view": {"stance": stance, "video_id": None}}})
    v = verdict(con)
    assert v["verdict"] == expected
    if stance is None:
        assert "has a video" in " ".join(v["reasons"])


def test_demand_still_needed_when_he_is_positive(con):
    add_video(con)
    snap(con, 60, 5)
    con.issues.update_one({}, {"$set": {"view": {"stance": "strong_positive"}}})
    assert verdict(con)["verdict"] == "WAIT"


def test_your_view_beats_the_ai(con):
    add_video(con)
    ai_on(con)
    con.videos.update_one({}, {"$set": {"views": [dict(symbol="CARLINDIA", name="Carlsberg", stance="positive", rank=None, ranked_out_of=None,
                                                         summary="s", his_positives=[], his_risks=[])]}})
    i = con.issues.find_one()
    assert pipeline.best_video(con, i, True)["source"] == "ai"
    v = pipeline.best_video(con, i | {"view": {"stance": "negative"}}, True)
    assert (v["stance"], v["source"]) == ("negative", "you")


def test_email_goes_out_before_opening_when_his_video_is_up(con, mailbox, at):
    t = datetime(2026, 12, 16, 19, 30, tzinfo=IST)
    at(t)
    pipeline.research_alerts(con)
    assert not mailbox
    add_video(con)
    pipeline.research_alerts(con)
    html = mailbox[0].get_body(("html",)).get_content()
    assert "video is out" in mailbox[0]["Subject"] and "t=78s" in html and "How the score" not in html


def test_matching_videos_by_title():
    t = "IPO Ranking - InCred Holdings IPO vs FIBE IPO vs Lalbaba Engineering IPO vs Veritas Finance IPO"
    assert web.in_title(t, "Social Worth Technologies Limited", "FIBE")
    assert web.in_title(t, "Veritas Finance Limited", "VERITASFIN") and web.in_title(t, "Lalbaba Engineering Limited", "LALBABA")
    assert web.in_title("Oyo IPO - Mauka ya dhokha?", "Oravel Stays Limited", "PRISMOYO", ["Oyo"])
    assert not web.in_title(t, "Carlsberg India Limited", "CARLINDIA")
    assert not web.in_title("Best hotel stocks and IPO news", "Hotel Polo Towers Limited", "HOTELPOLO")


def test_api_records_his_view(con, client):
    add_video(con)
    hdr = {"X-IPO": "1"}
    n = client.get("/api/issues").json()["issues"][0]["next"]
    assert n["owner"] == "you"
    assert client.post("/api/issues/CARLINDIA/view", json={"stance": "great"}, headers=hdr).status_code == 422
    assert client.post("/api/issues/CARLINDIA/view", json={"stance": "positive"}, headers=hdr).status_code == 200
    assert client.get("/api/issues").json()["issues"][0]["video"]["stance"] == "positive"


def test_seen_video_stops_the_nudge_but_keeps_your_choice(con, client):
    add_video(con)
    snap(con, 60, 30)
    con.issues.update_one({}, {"$set": {"view": {"stance": None, "video_id": "abcdefghijk"}}})
    assert "watch" in client.get("/api/issues").json()["issues"][0]["next"]["buttons"]
    client.post("/api/issues/CARLINDIA/view", json={"watched": True}, headers={"X-IPO": "1"})
    assert "watch" not in client.get("/api/issues").json()["issues"][0]["next"]["buttons"]
    assert con.issues.find_one()["view"]["video_id"] == "abcdefghijk"


def test_a_later_overview_does_not_replace_his_review(con):
    add_video(con)
    con.videos.update_one({}, {"$set": {"moments": [dict(label="His advice", t=5, quote="q")]}})
    con.videos.insert_one(dict(_id="shortclip01", title="Carlsberg IPO in 2 minutes", published="2026-12-18T10:00:00+00:00", status="fetched",
                               tries=0, views=[], segments=[[0, "x"]], matched=["CARLINDIA"], moments=[]))
    i = con.issues.find_one()
    assert pipeline.best_video(con, i, False)["id"] == "abcdefghijk"
    assert pipeline.best_video(con, i | {"view": {"video_id": "shortclip01"}}, False)["id"] == "shortclip01"


# --- phone alerts

def test_apply_alert_on_the_phone(con, ntfy):
    add_video(con)
    snap(con, 60, 30)
    con.issues.update_one({}, {"$set": {"mine": None}})
    pipeline.demand_alerts(con)
    posts = [j for m, _, j in ntfy if m == "POST"]
    assert len(posts) == 1                                  # decision and 10x arrive together as one message
    p = posts[0]
    assert p["priority"] == 5 and "2,380 shares" in p["message"] and "4:00 PM" in p["message"]
    assert p["actions"][0]["url"].startswith("https://www.youtube.com/") and len(p["message"]) < 400
    assert kinds(con) == ["10x", "decision"]


def test_phone_failure_is_retried_without_repeating_email(con, mailbox, ntfy):
    good(con)
    snap(con, 60, 5)
    ntfy.fail = httpx.ConnectError("down")
    pipeline.demand_alerts(con)
    a = con.alerts.find_one()
    assert (a["phone"], a["email"]) == ("failed", "sent")
    ntfy.fail = None
    pipeline.demand_alerts(con)
    a = con.alerts.find_one()
    assert a["phone"] == "sent" and a["error"] is None and len(mailbox) == 1


def test_holdings_are_never_sent(con, ntfy, at):
    t = datetime(2026, 12, 24, 9, 0, tzinfo=IST)
    at(t)
    con.issues.update_one({}, {"$set": {"mine": {"status": "allotted", "shares": 4321, "category": "big_hni"}}})
    pipeline.follow_up(con)
    sent = json.dumps([j for _, _, j in ntfy])
    assert "Expected to list" in sent and "4321" not in sent


def test_one_message_for_ipos_without_a_video(con, ntfy, at):
    con.issues.insert_one(dict(_id="OTHER", name="Other Foods Limited", start="2026-12-17", end="2026-12-21", price_low=1, price_high=2, lot=10))
    at(datetime(2026, 12, 17, 10, 45, tzinfo=IST))
    pipeline.research_alerts(con)
    pipeline.research_alerts(con)
    posts = [j for m, _, j in ntfy if m == "POST"]
    assert [p["title"] for p in posts] == ["2 IPOs opened today"]


def net(con, at, *when):
    at(datetime(2026, 12, *when, tzinfo=IST))
    return phone.safety_net(con), dbm.get_meta(con, "safety")


def test_safety_net_is_set_ahead_and_cancelled_once_decided(con, ntfy, at):
    assert net(con, at, 17, 12)[1] == {}                    # more than 3 days ahead: ntfy cannot hold it yet
    _, have = net(con, at, 19, 12)
    assert set(have) == {"wake-20261221", "check-20261221"}
    assert have["wake-20261221"]["at"].startswith("2026-12-21T14:10") and have["check-20261221"]["at"].startswith("2026-12-21T14:42")
    n = len(ntfy)
    net(con, at, 19, 13)
    assert len(ntfy) == n                                   # nothing changed, nothing sent
    ntfy.held.pop("check-20261221")                         # the server lost one: it is put back
    net(con, at, 19, 14)
    assert len(ntfy) == n + 1 and "check-20261221" in ntfy.held
    good(con)
    snap(con, 60, 30)
    at(NOW)
    pipeline.demand_alerts(con)
    _, have = net(con, at, 21, 14, 36)
    assert have == {} and ("DELETE", f"https://ntfy.sh/{phone.get_config(con)['topic']}/check-20261221", None) in ntfy


def test_safety_net_stays_if_the_decision_did_not_reach_the_phone(con, ntfy, at):
    net(con, at, 21, 12)
    snap(con, 60, 30)
    at(NOW)
    ntfy.fail = httpx.ConnectError("down")
    pipeline.demand_alerts(con)
    ntfy.fail = None
    assert "check-20261221" in net(con, at, 21, 14, 36)[1]


def test_early_warning_only_if_the_app_was_not_running(con, ntfy, at):
    net(con, at, 21, 12)
    con.runs.insert_one({"_id": "heartbeat", "since": datetime(2026, 12, 21, 14, 0, tzinfo=IST).isoformat()})
    assert "wake-20261221" in net(con, at, 21, 14, 7)[1]    # only just came back
    con.runs.update_one({"_id": "heartbeat"}, {"$set": {"since": datetime(2026, 12, 21, 11, 0, tzinfo=IST).isoformat()}})
    have = net(con, at, 21, 14, 7)[1]
    assert "wake-20261221" not in have and "check-20261221" in have


def test_skipping_the_last_ipo_cancels_its_warnings(con, ntfy, at):
    net(con, at, 21, 12)
    con.issues.update_one({}, {"$set": {"mine": {"status": "skipped"}}})
    assert net(con, at, 21, 12, 5)[1] == {}


def test_sleep_gaps_during_market_hours_are_recorded(con, at):
    last = datetime(2026, 12, 21, 11, 2, tzinfo=IST).isoformat()
    con.runs.insert_one({"_id": "heartbeat", "last_ok": last, "ts": last})
    at(datetime(2026, 12, 21, 13, 58, tzinfo=IST))
    pipeline.heartbeat(con)
    assert dbm.get_meta(con, "sleep_gaps")[0]["minutes"] == 176


def test_phone_api(con, client, ntfy):
    h = {"X-IPO": "1"}
    old = client.get("/api/phone").json()["topic"]
    assert len(old) == 23 and client.post("/api/test/phone", headers=h).json()["ok"]
    assert client.put("/api/phone", json={"on": True, "new_topic": True}, headers=h).json()["topic"] != old
    assert client.put("/api/phone", json={"on": True, "server": "file:///etc/passwd"}, headers=h).status_code == 422
    assert client.put("/api/phone", json={"on": False}).status_code == 403


# --- login

def test_everything_needs_the_password(con, client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "correct horse battery")
    monkeypatch.setenv("SESSION_SECRET", "s1")
    from ipo_tracker import api
    for r in api.app.routes:
        for m in getattr(r, "methods", None) or []:
            path = r.path.format(symbol="X", alert_id="X", name="watch") if "{" in r.path else r.path
            if path not in auth.OPEN_PATHS and m != "HEAD":
                assert client.request(m, path, headers={"X-IPO": "1"}).status_code == 401, (m, path)
    assert client.get("/api/session").json() == {"signed_in": False, "password": True}
    h = {"X-IPO": "1", "X-Forwarded-Proto": "https"}
    assert client.post("/api/login", json={"password": "nope"}, headers=h).status_code == 401
    r = client.post("/api/login", json={"password": "correct horse battery"}, headers=h)
    assert r.status_code == 200 and all(x in r.headers["set-cookie"] for x in ("HttpOnly", "Secure", "SameSite=lax"))
    cookie = {"Cookie": r.headers["set-cookie"].split(";")[0]}
    assert client.get("/api/issues", headers=cookie).status_code == 200
    assert client.get("/api/issues", headers={"Cookie": cookie["Cookie"][:-1] + "0x"}).status_code == 401
    monkeypatch.setenv("APP_PASSWORD", "a different password")
    assert client.get("/api/issues", headers=cookie).status_code == 401


def test_guessing_is_limited_per_address(con, client, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "correct horse battery")
    post = lambda ip, pw="x": client.post("/api/login", json={"password": pw}, headers={"X-IPO": "1", "X-Forwarded-For": ip}).status_code
    assert [post("1.1.1.1") for _ in range(6)] == [401] * 5 + [429]
    assert post("1.1.1.1", "correct horse battery") == 429 and post("2.2.2.2", "correct horse battery") == 200


def test_public_host_needs_a_strong_password(monkeypatch, con):
    auth.check_config()
    monkeypatch.setenv("APP_HOST", "ipo.example.com")
    for weak in ("", "short"):
        monkeypatch.setenv("APP_PASSWORD", weak)
        with pytest.raises(RuntimeError):
            auth.check_config()
    monkeypatch.setenv("APP_PASSWORD", "long enough password")
    auth.check_config()


def test_phone_links_open_the_app_when_it_is_public(con, ntfy, monkeypatch):
    monkeypatch.setenv("APP_HOST", "ipo.example.com")
    snap(con, 60, 30)
    pipeline.demand_alerts(con)
    p = [j for m, _, j in ntfy if m == "POST"][0]
    assert p["click"] == "https://ipo.example.com/app/#/ipo/CARLINDIA" and p["actions"][0]["label"] == "Open IPO"


def test_captions_are_not_requested_forever(con, monkeypatch):
    calls = []

    def refused(v):
        calls.append(v)
        raise http.SourceError("no captions")
    monkeypatch.setattr(pipeline.youtube, "recent_videos", lambda c: [dict(
        video_id="abcdefghijk", title="Carlsberg India IPO review", published="2026-12-16T13:45:06+00:00")])
    monkeypatch.setattr(pipeline.youtube, "transcript", refused)
    for _ in range(10):
        assert "1 matched" in pipeline.update_videos(con)
    assert len(calls) == pipeline.CAPTION_TRIES
    assert pipeline.assess(con, con.issues.find_one())["video"]["captions"] is False


# --- nightly update

NIGHT = datetime(2026, 12, 18, 22, 1, tzinfo=IST)


def night(con, at, monkeypatch):
    monkeypatch.setattr(pipeline, "update_gmp", lambda d: "ok")
    at(NIGHT)
    add_video(con)
    for ts, qib, big in ((NIGHT - timedelta(days=1, hours=3), .2, 1.2), (NIGHT - timedelta(hours=3), 2.5, 4.0)):
        snap(con, qib, big, ts=ts)


def test_nightly_update_says_where_it_stands_and_what_to_keep(con, ntfy, at, monkeypatch):
    night(con, at, monkeypatch)
    con.issues.insert_one(dict(_id="NOVIDEO", name="Quiet Foods Limited", start="2026-12-17", end="2026-12-22", price_low=1, price_high=2, lot=10))
    assert "digest" in pipeline.due_jobs(con)
    assert pipeline.digest(con) == "sent for 1" and pipeline.digest(con) == "nothing to send"
    p = [j for m, _, j in ntfy if m == "POST"][-1]
    assert p["title"] == "IPO update: Carlsberg India" and "Quiet" not in p["message"]
    assert "QIB 2.5x (yesterday 0.2x), big HNI 4.0x (yesterday 1.2x)." in p["message"]
    assert "₹10.1 lakh by Mon 21 Dec, 2:30 PM" in p["message"] and "overlap" not in p["message"]


def test_nightly_update_adds_up_overlapping_money_and_flags_strong_ones(con, ntfy, at, monkeypatch):
    night(con, at, monkeypatch)
    con.issues.insert_one(dict(_id="ANJALI", name="Anjali Labtech Limited", start="2026-12-18", end="2026-12-22", price_low=512, price_high=539, lot=27))
    con.videos.update_one({}, {"$push": {"matched": "ANJALI"}})
    con.snapshots.insert_one(dict(symbol="ANJALI", ts=NIGHT.isoformat(), source_time=NIGHT.isoformat(), qib=14, big_hni=12, small_hni=1, retail=1, hni=1, total=1))
    pipeline.digest(con)
    p = [j for m, _, j in ntfy if m == "POST"][-1]
    assert p["title"] == "Already past your rule: Anjali Labtech" and p["priority"] == 4
    assert "can't be withdrawn" in p["message"] and "These overlap, so applying to all needs ₹20.2 lakh." in p["message"]
    assert len(p["message"]) < 1500


def test_nightly_update_leaves_out_closed_applied_and_skipped(con, ntfy, at, monkeypatch):
    night(con, at, monkeypatch)
    for status in ("applied", "skipped"):
        con.issues.update_one({}, {"$set": {"mine": {"status": status}}})
        assert pipeline.digest(con) == "no IPOs with a video are open"
    con.issues.update_one({}, {"$set": {"mine": None, "end": "2026-12-18"}})
    assert pipeline.digest(con) == "no IPOs with a video are open"


def test_nightly_update_timing(con, at, monkeypatch):
    at(NIGHT - timedelta(minutes=5))
    assert "digest" not in pipeline.due_jobs(con)
    at(NIGHT)
    assert "digest" in pipeline.due_jobs(con)
    monkeypatch.setitem(pipeline.JOBS, "digest", (lambda d: "done", "fast"))
    pipeline.run_job(con, "digest")
    at(NIGHT + timedelta(minutes=30))
    assert "digest" not in pipeline.due_jobs(con)
    at(NIGHT + timedelta(hours=24))
    assert "digest" in pipeline.due_jobs(con)


def test_strong_demand_before_the_last_day_offers_to_apply_early(con, at):
    t = datetime(2026, 12, 18, 12, 0, tzinfo=IST)
    at(t)
    snap(con, 14, 12, ts=t)
    st, n = step(con, t)
    assert st == "open" and n["owner"] == "you" and "applied" in n["buttons"] and "can't be withdrawn" in n["text"]
