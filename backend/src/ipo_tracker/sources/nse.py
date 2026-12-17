"""NSE: issue list, category-wise subscription, documents, holidays, listing prices."""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime

from ..config import IST, nse_date
from .http import SourceError, get

API = "https://www.nseindia.com/api/"
HDR = {"Referer": "https://www.nseindia.com/market-data/all-upcoming-issues-ipo", "Accept": "application/json"}
MAINBOARD = {"EQ", "Equity"}
CATEGORY = {"1": "qib", "2": "hni", "2.1": "big_hni", "2.2": "small_hni", "3": "retail"}


def _json(path: str, **params):
    r = get(API + path, params=params or None, headers=HDR)
    try:
        return r.json()
    except ValueError as e:
        raise SourceError(f"NSE {path}: not JSON") from e


def price_band(text: str | None) -> tuple[float | None, float | None]:
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")]
    return (min(nums), max(nums)) if nums else (None, None)


def parse_issues(rows: list[dict]) -> list[dict]:
    """Keep mainboard equity only; drops SME, InvIT, REIT and debt."""
    out = []
    for r in rows:
        if r.get("series") not in MAINBOARD:
            continue
        start, end = nse_date(r.get("issueStartDate")), nse_date(r.get("issueEndDate"))
        if not (r.get("symbol") and start and end):
            continue
        lo, hi = price_band(r.get("issuePrice"))
        out.append(dict(symbol=r["symbol"], name=r["companyName"].strip(), start=start.isoformat(),
                        end=end.isoformat(), price_low=lo, price_high=hi))
    return out


def issues() -> list[dict]:
    rows = _json("all-upcoming-issues", category="ipo") + _json("ipo-current-issue")
    return list({i["symbol"]: i for i in parse_issues(rows)}.values())


def parse_detail(d: dict) -> dict:
    info = {x["title"]: (x["value"] or "") for x in (d.get("issueInfo") or {}).get("dataList", []) if x.get("title")}
    lot = re.search(r"\d[\d,]*", info.get("Bid Lot", ""))
    url = lambda v: v if v.startswith("https://nsearchives.nseindia.com/") else None
    return dict(
        lot=int(lot.group().replace(",", "")) if lot else None,
        registrar=info.get("Name of the Registrar", ""),
        urls={"rhp": url(info.get("Red Herring Prospectus", "")),
              "anchor": url(info.get("Anchor Allocation Report", ""))},
    )


def detail(symbol: str) -> dict:
    return parse_detail(_json("ipo-detail", symbol=symbol, series="EQ"))


def parse_subscription(d: dict) -> dict | None:
    out: dict = {}
    for r in d.get("dataList") or []:
        key = CATEGORY.get(str(r.get("srNo"))) or ("total" if r.get("category") == "Total" else None)
        if key:
            try:
                out[key] = round(float(r["noOfTotalMeant"]), 4)
            except (TypeError, ValueError):
                pass
    if "qib" not in out and "retail" not in out:
        return None
    m = re.search(r"\d{2}-\w{3}-\d{4} \d{2}:\d{2}:\d{2}", d.get("updateTime") or "")
    out["source_time"] = (datetime.strptime(m.group(), "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).isoformat()
                          if m else None)
    return out


def subscription(symbol: str) -> dict | None:
    """Times-subscribed per category, NSE + BSE consolidated."""
    return parse_subscription(_json("ipo-active-category", symbol=symbol))


def past_issues() -> list[dict]:
    return _json("public-past-issues")


def trading_holidays() -> list[str]:
    rows = _json("holiday-master", type="trading").get("CM", [])
    return [d.isoformat() for r in rows if (d := nse_date(r.get("tradingDate")))]


def nifty_mood() -> dict:
    for r in _json("allIndices")["data"]:
        if r["index"] == "NIFTY 50":
            return {"last": r["last"], "pct_30d": float(r["perChange30d"]),
                    "pct_1w": round((r["last"] / r["oneWeekAgoVal"] - 1) * 100, 2)}
    raise SourceError("NIFTY 50 missing from allIndices")


def pdfs_from_zip(url: str) -> dict[str, bytes]:
    """Read PDFs in memory; nothing from the archive is written using its own file names."""
    r = get(url, headers=HDR)
    out = {}
    try:
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            for i in z.infolist():
                if i.filename.lower().endswith(".pdf") and i.file_size < 80_000_000:
                    out[i.filename.rsplit("/", 1)[-1]] = z.read(i)
    except zipfile.BadZipFile as e:
        raise SourceError("NSE document is not a valid zip") from e
    return out


def daily_prices(day: date) -> dict[str, tuple[float, float]] | None:
    """{symbol: (open, close)} for a trading day; None if the file does not exist."""
    r = get(f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv",
            headers=HDR, missing_ok=True)
    if r is None:
        return None
    out = {}
    for row in csv.DictReader(io.StringIO(r.text), skipinitialspace=True):
        if (row.get("SERIES") or "").strip() in {"EQ", "BE"}:
            try:
                out[row["SYMBOL"].strip()] = (float(row["OPEN_PRICE"]), float(row["CLOSE_PRICE"]))
            except (ValueError, TypeError):
                continue
    return out
