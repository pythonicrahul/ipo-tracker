"""IST time helpers and user settings. Settings live in MongoDB; secrets only in the environment."""
from __future__ import annotations

import os
import re
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

IST = ZoneInfo("Asia/Kolkata")
TASKS = ("rhp", "anchors", "video", "news")
Task = Literal["rhp", "anchors", "video", "news"]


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


class ModelChoice(BaseModel):
    provider: Literal["anthropic", "openrouter"] = "anthropic"
    model: str = Field("claude-opus-5-5", pattern=r"^[~\w./:-]{3,120}$")


Weight = Field(ge=0, le=100)


class Settings(BaseModel):
    """Every rule the app applies. Changing one changes decisions, never how facts are read."""
    youtube_channel_id: str = Field("UCWHCXSKASuSzao_pplQ7SPw", pattern=r"^UC[\w-]{22}$")      # Anant Ladha
    ai_enabled: bool = False        # off: your demand rule and his view decide, and no model is ever called
    models: dict[Task, ModelChoice] = Field(default_factory=lambda: {t: ModelChoice() for t in TASKS})
    monthly_llm_budget_usd: float = Field(25, ge=0, le=1000)
    trigger_qib: float = Field(10, gt=0)
    trigger_big_hni: float = Field(10, gt=0)
    min_expected_gain_pct: float = 5
    min_score: float = Field(55, ge=0, le=100)
    tax_pct: float = Field(20.8, ge=0, le=60)
    bad_listing_pct: float = Field(-15, le=0)      # worst case, until the backtest supplies one
    decision_time: str = "14:30"
    bank_cutoff: str = "16:00"
    digest_on: bool = True          # nightly update on IPOs Anant Ladha has covered
    digest_time: str = "22:00"
    weights_research: dict[str, float] = {"gmp": 25, "anchor": 20, "valuation": 15, "fundamentals": 15, "video": 15, "mood": 10}
    weights_final: dict[str, float] = {"gmp": 15, "anchor": 10, "valuation": 5, "fundamentals": 5, "video": 10, "mood": 5,
                                       "qib": 30, "big_hni": 15, "retail": 5}

    @field_validator("decision_time", "bank_cutoff", "digest_time")
    @classmethod
    def _time(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("use 24-hour HH:MM")
        return v

    @field_validator("models")
    @classmethod
    def _models(cls, v: dict) -> dict:
        return {t: v.get(t) or ModelChoice() for t in TASKS}

    @field_validator("weights_research", "weights_final")
    @classmethod
    def _weights(cls, v: dict, info) -> dict:
        want = {"gmp", "anchor", "valuation", "fundamentals", "video", "mood"}
        if info.field_name == "weights_final":
            want |= {"qib", "big_hni", "retail"}
        if set(v) != want:
            raise ValueError(f"needs exactly these weights: {', '.join(sorted(want))}")
        if any(x < 0 for x in v.values()) or sum(v.values()) <= 0:
            raise ValueError("weights must be zero or more, and not all zero")
        return v
