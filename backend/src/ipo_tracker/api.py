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

from . import alerts, auth, backtest, lifecycle, phone, pipeline, video_ai
from .config import Settings, now, secret
from .db import get_db, get_meta, get_settings, prepare, set_meta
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
        rows.append({k: v[k] for k in ("phase", "phase_label", "next", "checks", "money", "gmp", "snap", "gain", "funds", "allotment_day", "listing_day", "crossed")}
                    | {"symbol": i["_id"], **{k: i.get(k) for k in ("name", "start", "end", "price_low", "price_high", "lot", "mine", "result")},
                       "verdict": v["decision"]["verdict"], "headline": v["decision"]["headline"],
                       "video": v["video"] and {k: v["video"][k] for k in ("id", "url", "title", "stance", "source")}})
    s = get_settings(db)
    return {"issues": rows, "decision_time": s.decision_time, "pipeline": get_meta(db, "pipeline", []), "now": now().isoformat(),
            "rule": {"qib": s.trigger_qib, "big_hni": s.trigger_big_hni, "gmp": s.trigger_gmp}}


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


@app.post("/api/videos/{video_id}/reread", dependencies=WRITE)
def reread(video_id: str, db=Depends(get_db)):
    """Let the AI go through one video again now."""
    v = db.videos.find_one({"_id": video_id})
    if not v:
        raise HTTPException(404, "no such video")
    if not video_ai.is_on(get_settings(db)):
        return {"ok": False, "message": "No AI key is set"}
    week = (now().date() - pipeline.timedelta(days=8)).isoformat()
    candidates = list(db.issues.find({"end": {"$gte": week}}, {"name": 1}).sort("_id", 1))
    try:
        facts = video_ai.understand(db, v, candidates, fresh=True)
    except video_ai.Unavailable as e:
        return {"ok": False, "message": str(e)}
    views = [x | {"symbol": pipeline.match_symbol(x, candidates)} for x in facts["ipos"]]
    db.videos.update_one({"_id": video_id}, {"$set": {"views": views, "read_by": facts["model"], "status": "done", "tries": 0}})
    said = "; ".join(f"{x['name']}: {x['stance'].replace('_', ' ')}" for x in views) or "he analyses no IPO in it"
    return {"ok": True, "message": f"{facts['model']} says {said}"}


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
    set_meta(db, "settings", s.model_dump())
    return s


@app.get("/api/health")
def health(db=Depends(get_db)):
    runs, s = {r["_id"]: r for r in db.runs.find()}, get_settings(db)
    calls = list(db.llm_calls.find({}, {"result": 0, "_id": 0}).sort("ts", -1).limit(30))
    return {"jobs": [{"name": j, "queue": q, **{k: runs.get(j, {}).get(k) for k in ("ok", "ts", "last_ok", "message", "seconds", "running")}}
                     for j, (_, q) in pipeline.JOBS.items()],
            "scheduler_minutes": round(min(pipeline.minutes_since(db, "heartbeat"), 99999), 1),
            "keys": {"email": alerts.configured(), "phone": phone.is_on(db)},
            "ai": {"using": video_ai.chain(s), "wanted": s.video_ai,
                   "keys": {p: bool(secret(k)) for p, (k, _) in video_ai.PROVIDERS.items()},
                   "models": {p: m for p, (_, m) in video_ai.PROVIDERS.items()}},
            "sleep_gaps": [g for g in get_meta(db, "sleep_gaps", []) if g["to"] >= (now() - pipeline.timedelta(days=3)).isoformat()],
            "spent": round(video_ai.spent_this_month(db), 3), "budget": s.monthly_llm_budget_usd, "calls": calls}


@app.post("/api/jobs/{name}", dependencies=WRITE)
def run_now(name: str):
    if name not in pipeline.JOBS:
        raise HTTPException(404, "no such job")
    enqueue(name)
    return {"queued": name}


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
