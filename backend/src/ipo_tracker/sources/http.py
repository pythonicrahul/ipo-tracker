"""Shared HTTP client: polite pacing, retries, and a host allowlist that also covers redirects."""
from __future__ import annotations

import time
from urllib.parse import urlsplit

import httpx

ALLOWED = ("nseindia.com", "nseindia.in", "sebi.gov.in", "youtube.com", "ipowatch.in", "news.google.com")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0 Safari/537.36")
MAX_BYTES = 80 * 1024 * 1024


class SourceError(RuntimeError):
    pass


def _check_host(request: httpx.Request) -> None:
    host = request.url.host
    if not any(host == h or host.endswith("." + h) for h in ALLOWED):
        raise SourceError(f"refusing to contact unexpected host {host}")


_client = httpx.Client(follow_redirects=True, timeout=60, headers={"User-Agent": UA, "Accept": "*/*"},
                       event_hooks={"request": [_check_host]})
_last: dict[str, float] = {}


def get(url: str, *, pace: float = 0.5, tries: int = 3, missing_ok: bool = False, **kw) -> httpx.Response | None:
    host = urlsplit(url).hostname or ""
    err = ""
    for attempt in range(tries):
        wait = pace - (time.monotonic() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            r = _client.get(url, **kw)
            _last[host] = time.monotonic()
            if r.status_code == 404 and missing_ok:
                return None
            if r.status_code == 200:
                if len(r.content) > MAX_BYTES:
                    raise SourceError(f"{host}: response too large")
                return r
            err = f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            err = type(e).__name__
        time.sleep(2 ** attempt)
    raise SourceError(f"{host}: {err}")
