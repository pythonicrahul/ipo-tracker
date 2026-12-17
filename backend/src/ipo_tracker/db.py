"""MongoDB access.

issues     _id=symbol   dates, price, documents, your decisions, the app's last-day decision
facts      _id=SYM:kind what was read from documents, with the model used
snapshots  subscription over time          gmp    grey market quotes over time
videos     _id=video id                    alerts _id=SYM:kind (this is the send-once guard)
history    _id=symbol   past IPOs          runs   _id=job name
llm_calls  every AI call, its cost and cached answer
meta       settings, holidays, nifty, calibration, pipeline
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from .config import Settings, now

SEED = Path(os.environ.get("SEED_DIR", Path(__file__).resolve().parents[2] / "seed"))


@lru_cache
def get_db() -> Database:
    client = MongoClient(os.environ.get("MONGO_URL", "mongodb://mongo:27017"), serverSelectionTimeoutMS=5000)
    return client[os.environ.get("MONGO_DB", "ipo")]


def prepare(db) -> None:
    """Indexes and first-run seed. Safe to call on every start."""
    db.snapshots.create_index([("symbol", ASCENDING), ("ts", DESCENDING)])
    db.gmp.create_index([("symbol", ASCENDING), ("ts", DESCENDING)])
    db.alerts.create_index([("ts", DESCENDING)])
    db.llm_calls.create_index([("ts", DESCENDING)])
    db.login_fails.create_index("at", expireAfterSeconds=3600)
    f = SEED / "history.json"
    if f.exists() and db.history.count_documents({}) == 0:
        db.history.insert_many(json.loads(f.read_text()))


def get_meta(db, key: str, default=None):
    d = db.meta.find_one({"_id": key})
    return d["value"] if d else default


def set_meta(db, key: str, value) -> None:
    db.meta.replace_one({"_id": key}, {"_id": key, "value": value, "ts": now().isoformat()}, upsert=True)


def get_settings(db) -> Settings:
    return Settings(**(get_meta(db, "settings") or {}))


def put_fact(db, symbol: str, kind: str, body: dict) -> None:
    db.facts.replace_one({"_id": f"{symbol}:{kind}"},
                         {"_id": f"{symbol}:{kind}", "symbol": symbol, "kind": kind, "ts": now().isoformat(), "body": body},
                         upsert=True)


def get_fact(db, symbol: str, kind: str) -> dict | None:
    d = db.facts.find_one({"_id": f"{symbol}:{kind}"})
    return d["body"] if d else None


def latest_snapshot(db, symbol: str) -> dict | None:
    return db.snapshots.find_one({"symbol": symbol}, {"_id": 0}, sort=[("ts", DESCENDING)])
