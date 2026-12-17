"""Single-user password login with a signed cookie.

APP_PASSWORD protects everything under /api. It may be empty only while the app is reachable from this
computer alone; with any public host name configured, the app refuses to start without a strong one.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, Response

from .config import secret

COOKIE, DAYS = "ipo_session", 30
LOCAL = ["localhost", "127.0.0.1", "api"]
OPEN_PATHS = {"/api/ping", "/api/session", "/api/login"}
MAX_FAILS, WINDOW = 5, timedelta(minutes=15)


def allowed_hosts() -> list[str]:
    return LOCAL + [h.strip() for h in os.environ.get("APP_HOST", "").split(",") if h.strip()]


def check_config() -> None:
    if len(allowed_hosts()) > len(LOCAL) and len(secret("APP_PASSWORD") or "") < 12:
        raise RuntimeError("APP_HOST is set, so APP_PASSWORD must be at least 12 characters")


def _sign(issued: str) -> str:
    # Keyed by the password, so changing it signs every device out.
    key = hashlib.sha256(f"{secret('SESSION_SECRET') or ''}|{secret('APP_PASSWORD')}".encode()).digest()
    return hmac.new(key, f"session|{issued}".encode(), hashlib.sha256).hexdigest()


def signed_in(request: Request) -> bool:
    if not secret("APP_PASSWORD"):
        return True
    issued, _, signature = request.cookies.get(COOKIE, "").partition(".")
    if not issued.isdigit() or not hmac.compare_digest(signature, _sign(issued)):
        return False
    return 0 <= time.time() - int(issued) < DAYS * 86400


def login(db, request: Request, response: Response, password: str) -> None:
    ip = request.headers.get("x-forwarded-for", "").split(",")[-1].strip() or (request.client.host if request.client else "?")
    cutoff = datetime.now(timezone.utc) - WINDOW
    if db.login_fails.count_documents({"ip": ip, "at": {"$gte": cutoff}}) >= MAX_FAILS:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes")
    if not hmac.compare_digest(password.encode(), (secret("APP_PASSWORD") or "").encode()) or not password:
        db.login_fails.insert_one({"ip": ip, "at": datetime.now(timezone.utc)})
        raise HTTPException(401, "Wrong password")
    issued = str(int(time.time()))
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, f"{issued}.{_sign(issued)}", max_age=DAYS * 86400, httponly=True, secure=https, samesite="lax")
