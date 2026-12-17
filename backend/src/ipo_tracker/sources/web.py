"""Grey market premium (ipowatch.in), SEBI RHP lookup, and Google News headlines."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html import unescape

from bs4 import BeautifulSoup

from .http import SourceError, get

GMP_URL = "https://ipowatch.in/ipo-grey-market-premium-latest-ipo-gmp/"
SEBI_URL = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=11"
_NOISE = {"limited", "ltd", "india", "ipo", "the", "private", "pvt", "and", "company", "co"}


def words(name: str) -> list[str]:
    name = re.sub(r"\(.*?\)", " ", name.lower())
    return [w for w in re.findall(r"[a-z0-9]+", name) if w not in _NOISE]


def same_company(a: str, b: str) -> bool:
    """Match short names to legal names on leading words ('Carlsberg' = 'Carlsberg India Limited')."""
    x, y = words(a), words(b)
    n = min(len(x), len(y))
    return n > 0 and x[:n] == y[:n] and (n > 1 or len(x[0]) > 3)


# First words too common to identify a company on their own
_GENERIC = {"hotel", "hotels", "national", "global", "united", "indian", "bharat", "capital", "finance", "financial", "digital",
            "power", "energy", "health", "healthcare", "life", "steel", "tech", "technologies", "solar", "green", "royal", "super",
            "prime", "first", "great", "state", "central", "city", "smart", "bank", "home", "shree", "shri", "silver", "gold", "market"}


def in_title(title: str, name: str, symbol: str, aliases: list[str] = ()) -> bool:
    """Is this company named in a video title? Uses its name, NSE symbol, or a known brand name such as Oyo."""
    have = re.findall(r"[a-z0-9]+", title.lower())
    if symbol.lower() in have or any(a.lower() in have for a in aliases):
        return True
    w = words(name)
    if not w:
        return False
    if len(w[0]) >= 4 and w[0] not in _GENERIC:
        return w[0] in have
    return len(w) > 1 and any(have[i:i + 2] == w[:2] for i in range(len(have)))


def parse_gmp(html: str) -> list[dict]:
    """The visible table omits some IPOs, so also read the fuller list embedded in the page data."""
    out: dict[str, dict] = {}
    data = re.sub(r'\\+"', '"', html)
    for rec in re.findall(r'\{"id":\d+,"slug":"[^{}]*\}', data):
        f = lambda k: (re.search(rf'"{k}":("([^"]*)"|-?[\d.]+)', rec) or [None] * 3)
        name, kind, status, prem, pct = f("name")[2], f("type")[2], f("issueStatus")[2], f("gmp")[1], f("premiumPct")[1]
        if not (name and kind and prem and pct):
            continue
        dates = {k: f(k)[2] for k in ("openDate", "closeDate", "priceBand")}
        if float(prem) == 0 and status == "Upcoming":
            prem = pct = None        # the site shows 0 before any quote exists
        out[unescape(name)] = dict(name=unescape(name), premium=prem and float(prem), pct=pct and float(pct),
                                   type=kind, status=status, updated="", **dates)
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        head = [c.get_text(" ", strip=True).upper() for c in table.find_all("th")]
        if "IPO GMP" not in head or "IPO NAME" not in head:
            continue
        for tr in table.find_all("tr"):
            cells = [c.get_text("", strip=True) for c in tr.find_all("td")]
            if len(cells) < len(head):
                continue
            row = dict(zip(head, cells))
            prem = re.search(r"([+-]?)\s*₹\s*(-?[\d,.]+)", row["IPO GMP"])
            pct = re.search(r"\((-?[\d.]+)%\)", row.get("UNLISTED PRICE", ""))
            if not prem or not pct:
                continue
            val = float(prem.group(2).replace(",", "")) * (-1 if prem.group(1) == "-" else 1)
            if val == 0 and row.get("STATUS") == "Upcoming":
                continue
            out.setdefault(row["IPO NAME"], {}).update(name=row["IPO NAME"], premium=val, pct=float(pct.group(1)),
                                        type=row.get("TYPE", ""), updated=row.get("LAST UPDATED", ""))
    return list(out.values())


def gmp() -> list[dict]:
    rows = parse_gmp(get(GMP_URL).text)
    if not rows:
        raise SourceError("GMP table not found; the page layout may have changed")
    return rows


def sebi_rhp_page(name: str) -> str | None:
    """Link to the company's RHP page on SEBI, for the email."""
    html = get(SEBI_URL).text
    for url, title in re.findall(r'href="(https://www\.sebi\.gov\.in/filings/[^"]+)"[^>]*?title="([^"<]+)', html):
        if "RHP" in title and same_company(unescape(title).split(" - ")[0], name):
            return url
    return None


def headlines(name: str, limit: int = 20) -> list[dict]:
    q = f'"{re.sub(r" (Limited|Ltd)$", "", name)}" IPO when:14d'
    r = get("https://news.google.com/rss/search", params={"q": q, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    return [dict(title=i.findtext("title") or "", link=i.findtext("link") or "", date=i.findtext("pubDate") or "")
            for i in ET.fromstring(r.content).iter("item")][:limit]
