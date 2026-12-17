"""Alerts with send-once protection. Every alert is kept in the app and sent to each channel that is set up:
your phone (ntfy) and, optionally, email."""
from __future__ import annotations

import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from jinja2 import Environment, PackageLoader, select_autoescape

from . import phone
from .config import now, secret


def rupees(x: float | None) -> str:
    """Indian digit grouping: 1004062 -> ₹10,04,062."""
    if x is None:
        return "–"
    s, sign = str(abs(round(x))), "-" if round(x) < 0 else ""
    if len(s) > 3:
        s = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", s[:-3]) + "," + s[-3:]
    return f"{sign}₹{s}"


env = Environment(loader=PackageLoader("ipo_tracker"), autoescape=select_autoescape(default=True, default_for_string=True),
                  trim_blocks=True, lstrip_blocks=True)
env.filters.update(rupees=rupees, times=lambda x: "–" if x is None else f"{x:.1f}x",
                   pct=lambda x: "–" if x is None else f"{x:.1f}%",
                   day=lambda s: datetime.fromisoformat(s).strftime("%a %d %b") if s else "–")


def configured() -> bool:
    return bool(secret("GMAIL_ADDRESS") and secret("GMAIL_APP_PASSWORD"))


def already_sent(db, symbol: str, kind: str) -> bool:
    """False while a channel has failed, so the next run tries that channel again."""
    d = db.alerts.find_one({"_id": f"{symbol}:{kind}"}, {"email": 1, "phone": 1})
    return bool(d) and "failed" not in (d.get("email"), d.get("phone"))


def calendar_invite(uid: str, title: str, start: datetime, note: str) -> str:
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    esc = lambda s: s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ipo-tracker//EN", "METHOD:PUBLISH", "BEGIN:VEVENT",
        f"UID:{uid}@ipo-tracker", f"DTSTAMP:{f(now())}", f"DTSTART:{f(start)}", f"DTEND:{f(start + timedelta(minutes=30))}",
        f"SUMMARY:{esc(title)}", f"DESCRIPTION:{esc(note)}",
        "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(title)}", "TRIGGER:-PT15M", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR", ""])


def send(db, symbol: str, kind: str, subject: str, template: str, ctx: dict, ics: str | None = None,
         push: dict | None = None, quiet: bool = False) -> bool:
    """Returns True if something was recorded or retried. `push` holds the short phone version.
    `quiet` keeps the alert in the app only."""
    if already_sent(db, symbol, kind):
        return False
    key = f"{symbol}:{kind}"
    old = db.alerts.find_one({"_id": key}, {"email": 1, "phone": 1, "ts": 1}) or {}
    subject = re.sub(r"[\r\n]+", " ", subject)
    html = env.get_template(template).render(subject=subject, made=now().strftime("%d %b %Y, %I:%M %p IST"), **ctx)
    row = dict(_id=key, symbol=symbol, kind=kind, subject=subject, html=html, ts=old.get("ts") or now().isoformat(),
               meta=ctx.get("meta") or {}, email=old.get("email", "off"), phone=old.get("phone", "off"), error=None)
    errors = []
    if phone.is_on(db) and not quiet and row["phone"] != "sent":
        try:
            p = {"text": " ".join(ctx.get("lines") or []) or subject} | (push or {})
            phone.publish(db, subject, **p)
            row["phone"] = "sent"
        except phone.PhoneError as e:
            row["phone"] = "failed"
            errors.append(str(e))
    if configured() and not quiet and row["email"] != "sent":
        try:
            _email(subject, html, ics)
            row["email"] = "sent"
        except (smtplib.SMTPException, OSError) as e:
            row["email"] = "failed"
            errors.append(f"email: {type(e).__name__}: {str(e)[:120]}")
    row["error"] = "; ".join(errors) or None
    db.alerts.replace_one({"_id": key}, row, upsert=True)
    return True


def _email(subject: str, html: str, ics: str | None) -> None:
    msg = EmailMessage()
    msg["Subject"], msg["From"] = subject, secret("GMAIL_ADDRESS")
    msg["To"] = secret("ALERT_TO") or secret("GMAIL_ADDRESS")
    msg.set_content("This message needs an HTML-capable mail app.\n\n" + subject)
    msg.add_alternative(html, subtype="html")
    if ics:
        msg.add_attachment(ics.encode(), maintype="text", subtype="calendar", filename="last-day-reminder.ics")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(secret("GMAIL_ADDRESS"), secret("GMAIL_APP_PASSWORD"))
        s.send_message(msg)
