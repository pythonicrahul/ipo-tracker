"""IST time helpers and user settings. Settings live in MongoDB; secrets only in the environment."""
from __future__ import annotations

import os
import re
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

IST = ZoneInfo("Asia/Kolkata")

def now() -> datetime:
    return datetime.now(IST)


def hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def get_clock(value: str) -> str:
    """14:30 -> 2:30 PM"""
    return hhmm(value).strftime("%-I:%M %p")


def nse_date(value: str | None) -> date | None:
    """Parse NSE's 16-Dec-2026 / 16-DEC-2026 dates."""
    try:
        return datetime.strptime((value or "").strip().title(), "%d-%b-%Y").date()
    except ValueError:
        return None


def secret(name: str) -> str | None:
    return (os.environ.get(name) or "").strip() or None


class Settings(BaseModel):
    """Every rule the app applies."""
    youtube_channel_id: str = Field("UCWHCXSKASuSzao_pplQ7SPw", pattern=r"^UC[\w-]{22}$")      # Anant Ladha
    # Big HNI needs all three. Otherwise retail, if demand or the grey market is at least decent. Otherwise skip.
    trigger_qib: float = Field(20, gt=0)
    trigger_big_hni: float = Field(20, gt=0)
    trigger_gmp: float = Field(25, ge=-50, le=300)          # grey market premium, %
    retail_min_qib: float = Field(5, ge=0)                  # 0 means retail for everything
    hni_slots: int = Field(1, ge=1, le=10)                  # big HNI bids you have money for at one time
    tax_pct: float = Field(20.8, ge=0, le=60)
    bad_listing_pct: float = Field(-15, le=0)               # worst case, until the backtest supplies one
    decision_time: str = "14:30"
    bank_cutoff: str = "16:00"
    digest_on: bool = True          # nightly update on IPOs Anant Ladha has covered
    digest_time: str = "22:00"
    video_ai: Literal["auto", "off", "gemini", "groq", "anthropic", "openrouter"] = "auto"     # auto: free ones with a key
    video_model: str | None = Field(None, pattern=r"^[~\w./:-]{3,120}$")                       # None: the provider's default
    monthly_llm_budget_usd: float = Field(10, ge=0, le=1000)

    @field_validator("decision_time", "bank_cutoff", "digest_time")
    @classmethod
    def _time(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("use 24-hour HH:MM")
        return v
