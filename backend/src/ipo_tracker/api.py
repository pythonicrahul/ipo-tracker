"""HTTP API for the web app. Reachable only through the web container, and behind the login in auth.py."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from pymongo.errors import PyMongoError

from . import alerts, auth, backtest, lifecycle, phone, pipeline
from .analysis import extract
from .config import TASKS, ModelChoice, Settings, now, secret
from .db import get_db, get_meta, get_settings, prepare, set_meta
from .llm import providers
from .worker import enqueue

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_):
    auth.check_config()
    prepare(get_db())
    if "bands" not in (backtest.calibration(get_db()) or {}) and get_db().history.count_documents({}) > 50:
        backtest.report(get_db())
    yield


def same_origin(x_ipo: str | None = Header(None)) -> None:
    """Other websites cannot send this header to us, so they cannot trigger changes from your browser."""
    if x_ipo != "1":
        raise HTTPException(403, "missing X-IPO header")


app = FastAPI(title="IPO tracker", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=auth.allowed_hosts())
WRITE = [Depends(same_origin)]


@app.middleware("http")
async def require_login(request: Request, call_next):
    if request.url.path not in auth.OPEN_PATHS and not auth.signed_in(request):
        return JSONResponse({"detail": "Sign in first"}, 401)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


class Login(BaseModel):
    password: str = Field(max_length=200)


@app.get("/api/session")
def session(request: Request):
    return {"signed_in": auth.signed_in(request), "password": bool(secret("APP_PASSWORD"))}


@app.post("/api/login", dependencies=WRITE)
def login(body: Login, request: Request, response: Response, db=Depends(get_db)):
    auth.login(db, request, response, body.password)
    return {"signed_in": True}


@app.post("/api/logout", dependencies=WRITE)
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"signed_in": False}


def view(db, i: dict) -> dict:
    cfg, at, a = get_settings(db), now(), pipeline.assess(db, i)
    st = lifecycle.stage(i, a["allotment_day"], a["listing_day"], at)
    action = lifecycle.next_action(i, st, a, cfg, at)
    a.pop("meta")
    return a | {"phase": st, "phase_label": lifecycle.STAGE_LABEL[st], "next": action}


def find(db, symbol: str) -> dict:
    i = db.issues.find_one({"_id": symbol.upper()})
    if not i:
        raise HTTPException(404, "no such IPO")
    return i


@app.get("/api/issues")
def issues(db=Depends(get_db)):
    """Current IPOs, plus any you applied to that have not finished, plus recent results."""
    recent = (now() - pipeline.timedelta(days=21)).date().isoformat()
    rows = []
    for i in db.issues.find({"end": {"$gte": recent}}).sort([("end", 1), ("_id", 1)]):
        v = view(db, i)
        rows.append({k: v[k] for k in ("phase", "phase_label", "next", "card", "gmp", "snap", "gain", "funds", "allotment_day", "listing_day", "crossed")}
                    | {"symbol": i["_id"], **{k: i.get(k) for k in ("name", "start", "end", "price_low", "price_high", "lot", "mine", "result")},
                       "verdict": v["decision"]["verdict"],
                       "video": v["video"] and {k: v["video"][k] for k in ("id", "url", "title", "stance", "source")}})
    s = get_settings(db)
    return {"issues": rows, "ai": s.ai_enabled, "decision_time": s.decision_time, "pipeline": get_meta(db, "pipeline", []), "now": now().isoformat(),
            "rule": {"qib": s.trigger_qib, "big_hni": s.trigger_big_hni}}


@app.get("/api/issues/{symbol}")
def issue(symbol: str, db=Depends(get_db)):
    i = find(db, symbol)
    return view(db, i) | {
        "snapshots": list(db.snapshots.find({"symbol": i["_id"]}, {"_id": 0}).sort("ts", 1)),
        "gmp_series": list(db.gmp.find({"symbol": i["_id"]}, {"_id": 0}).sort("ts", 1)),
        "alerts": list(db.alerts.find({"symbol": i["_id"]}, {"html": 0, "meta": 0}).sort("ts", -1)),
        "videos": [{"id": v["_id"], "title": v["title"]} for v in db.videos.find({}, {"title": 1}).sort("published", -1).limit(30)]}


class View(BaseModel):
    stance: Literal["strong_positive", "positive", "neutral", "cautious", "negative"] | None = None
    watched: bool = False          # you have seen it; stop suggesting it
    video_id: str | None = Field(None, pattern=r"^[\w-]{11}$")       # only when you pick a different video


@app.post("/api/issues/{symbol}/view", dependencies=WRITE)
def record_view(symbol: str, body: View, db=Depends(get_db)):
    """Your reading of his view on this IPO."""
    i = find(db, symbol)
    if body.video_id and not db.videos.find_one({"_id": body.video_id}):
        raise HTTPException(422, "unknown video")
    db.issues.update_one({"_id": i["_id"]}, {"$set": {"view": {**(i.get("view") or {}), **body.model_dump(exclude_unset=True), "ts": now().isoformat()}}})
    return view(db, find(db, symbol))["next"]


class UserAction(BaseModel):
    action: Literal["applied", "skip", "allotted", "not_allotted", "undo"]
    category: str | None = None
    shares: int | None = Field(None, ge=1, le=10_000_000)


@app.post("/api/issues/{symbol}/action", dependencies=WRITE)
def act(symbol: str, body: UserAction, db=Depends(get_db)):
    i = find(db, symbol)
    try:
        mine = lifecycle.apply_user_action(i, body.action, body.category, body.shares, now())
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    db.issues.update_one({"_id": i["_id"]}, {"$set": {"mine": mine}})
    if phone.is_on(db):
        enqueue("safety_net")
    return view(db, find(db, symbol))["next"]


@app.post("/api/issues/{symbol}/reread", dependencies=WRITE)
def reread(symbol: str, db=Depends(get_db)):
    """Forget what was read for this IPO and read it again with the current models."""
    i = find(db, symbol)
    db.facts.delete_many({"symbol": i["_id"]})
    db.videos.update_many({"views.symbol": i["_id"]}, {"$set": {"status": "fetched", "tries": 0}})
    enqueue("research")
    enqueue("videos")
    return {"ok": True}


@app.get("/api/alerts")
def alert_list(db=Depends(get_db)):
    return list(db.alerts.find({}, {"html": 0, "meta": 0}).sort("ts", -1).limit(100))


@app.get("/api/alerts/{alert_id}")
def alert(alert_id: str, db=Depends(get_db)):
    a = db.alerts.find_one({"_id": alert_id}, {"meta": 0})
    if not a:
        raise HTTPException(404, "no such alert")
    return a


@app.get("/api/backtest")
def study(db=Depends(get_db)):
    cal = backtest.calibration(db)
    recent = [dict(symbol=d["_id"], **{k: d[k] for k in ("listing_date", "qib", "big_hni", "retail", "gain")})
              for d in backtest.rows(db) if d["start"] >= "2026"]
    return {"study": cal, "recent": sorted(recent, key=lambda d: d["listing_date"], reverse=True)}


@app.get("/api/settings")
def settings(db=Depends(get_db)):
    return get_settings(db)


@app.put("/api/settings", dependencies=WRITE)
def save_settings(body: dict, db=Depends(get_db)):
    try:
        s = Settings(**body)
    except ValidationError as e:
        raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from e
    chosen = {c.model for c in s.models.values() if c.provider == "openrouter"}
    if chosen:
        try:
            unknown = chosen - set(providers.openrouter_models(db))
        except providers.Unavailable as e:
            raise HTTPException(503, str(e)) from e
        if unknown:
            raise HTTPException(422, f"not on OpenRouter, or no strict JSON support: {', '.join(sorted(unknown))}")
    set_meta(db, "settings", s.model_dump())
    return s


@app.get("/api/models")
def models(db=Depends(get_db)):
    try:
        router = sorted(providers.openrouter_models(db).values(), key=lambda m: m["id"])
    except providers.Unavailable:
        router = []
    return {"anthropic": [{"id": k, "name": k, "usd_in": v[0], "usd_out": v[1], "pdf": True} for k, v in providers.ANTHROPIC_PRICES.items()],
            "openrouter": router}


@app.get("/api/health")
def health(db=Depends(get_db)):
    runs, s = {r["_id"]: r for r in db.runs.find()}, get_settings(db)
    calls = list(db.llm_calls.find({}, {"result": 0, "_id": 0}).sort("ts", -1).limit(30))
    return {"jobs": [{"name": j, "queue": q, **{k: runs.get(j, {}).get(k) for k in ("ok", "ts", "last_ok", "message", "seconds", "running")}}
                     for j, (_, q) in pipeline.JOBS.items()],
            "scheduler_minutes": round(min(pipeline.minutes_since(db, "heartbeat"), 99999), 1),
            "keys": {"anthropic": bool(secret("ANTHROPIC_API_KEY")), "openrouter": bool(secret("OPENROUTER_API_KEY")), "email": alerts.configured(), "phone": phone.is_on(db)},
            "sleep_gaps": [g for g in get_meta(db, "sleep_gaps", []) if g["to"] >= (now() - pipeline.timedelta(days=3)).isoformat()],
            "ai": {"on": s.ai_enabled, "missing": sorted({providers.key_name(c.provider) for c in s.models.values()
                                                          if not secret(providers.key_name(c.provider))}) if s.ai_enabled else []},
            "spent": round(providers.spent_this_month(db), 3), "budget": s.monthly_llm_budget_usd, "calls": calls}


@app.post("/api/jobs/{name}", dependencies=WRITE)
def run_now(name: str):
    if name not in pipeline.JOBS:
        raise HTTPException(404, "no such job")
    enqueue(name)
    return {"queued": name}


class ModelTest(ModelChoice):
    task: Literal["rhp", "anchors", "video", "news"]


SAMPLE = [{"title": "Example Foods IPO subscribed 12 times on day 2", "date": ""}, {"title": "Example Foods faces tax notice before IPO", "date": ""}]


@app.post("/api/test/model", dependencies=WRITE)
def test_model(body: ModelTest, db=Depends(get_db)):
    """One small paid call through the chosen model, using the saved settings for everything else."""
    cfg = get_settings(db)
    saved = cfg.models[body.task]
    if (saved.provider, saved.model) != (body.provider, body.model):
        raise HTTPException(409, "save settings first")
    heads = "\n".join(h["title"] for h in SAMPLE)
    try:
        r = providers.ask(db, body.task, extract.NewsFacts, extract.SYSTEM, f"Headlines:\n{heads}\nSummarise the sentiment.",
                          effort="low", subject="test", fresh=True)
    except providers.Unavailable as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": f"Replied: {r['sentiment'].replace('_', ' ')}"}


class Phone(BaseModel):
    on: bool
    server: str = Field("https://ntfy.sh", pattern=r"^https?://[\w.-]+(:\d{1,5})?/?$", max_length=120)
    new_topic: bool = False


def phone_view(db) -> dict:
    standby = sorted((get_meta(db, "safety") or {}).values(), key=lambda m: m["at"])
    return phone.get_config(db) | {"standby": [m for m in standby if m["at"] > now().isoformat()]}


@app.get("/api/phone")
def phone_settings(db=Depends(get_db)):
    return phone_view(db)


@app.put("/api/phone", dependencies=WRITE)
def save_phone(body: Phone, db=Depends(get_db)):
    phone.configure(db, body.on, body.server, body.new_topic)
    if body.on:
        enqueue("safety_net")
    return phone_view(db)


@app.post("/api/test/phone", dependencies=WRITE)
def test_phone(db=Depends(get_db)):
    if not phone.is_on(db):
        return {"ok": False, "message": "Turn phone alerts on first"}
    try:
        phone.publish(db, "IPO tracker is connected", "Alerts will arrive like this.", priority=4, tags=["tada"])
    except phone.PhoneError as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": "Sent. It should arrive within a few seconds"}


@app.post("/api/test/email", dependencies=WRITE)
def test_email():
    if not alerts.configured():
        return {"ok": False, "message": "GMAIL_ADDRESS or GMAIL_APP_PASSWORD is not set"}
    try:
        alerts._email("IPO tracker test", "<p>Email works.</p>", None)
    except Exception as e:
        return {"ok": False, "message": f"{type(e).__name__}: {str(e)[:150]}"}
    return {"ok": True, "message": "Sent. Check your inbox"}


@app.get("/api/ping")
def ping(db=Depends(get_db)):
    try:
        db.command("ping")
    except PyMongoError as e:
        raise HTTPException(503, "database unavailable") from e
    return {"ok": True}
