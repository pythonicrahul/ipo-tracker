"""Channel RSS and Hindi auto-captions."""
from __future__ import annotations

import json
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .http import SourceError, get

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


def recent_videos(channel_id: str) -> list[dict]:
    r = get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": channel_id})
    return [dict(video_id=e.findtext("yt:videoId", "", NS), title=e.findtext("a:title", "", NS),
                 published=e.findtext("a:published", "", NS)) for e in ET.fromstring(r.content).findall("a:entry", NS)]


def is_ipo_title(title: str) -> bool:
    return bool(re.search(r"\bIPOs?\b|आईपीओ", title, re.I))


def parse_captions(raw: str, span: int = 15) -> list[list]:
    """[[start second, text], ...] in pieces of about `span` seconds."""
    out: list[list] = []
    for e in json.loads(raw)["events"]:
        text = re.sub(r"\s+", " ", "".join(s.get("utf8", "") for s in e.get("segs", []))).strip()
        if not text:
            continue
        t = e["tStartMs"] // 1000
        if out and t - out[-1][0] < span:
            out[-1][1] += " " + text
        else:
            out.append([t, text])
    return out


# Where he talks about each subject. This finds the moment; it does not judge what he thinks.
MOMENTS = (
    ("His advice", r"अप्लाई|अवॉइड|कंसीडर|मेरे हिसाब|रिस्की|(फर्स्ट|सेकंड|थर्ड|फोर्थ) नंबर|\bavoid\b|\bapply\b"),
    ("Listing gain talk", r"लिस्टिंग.{0,60}(%|परसेंट|प्रतिशत|गेन)|(%|परसेंट).{0,40}(लिस्टिंग|गेन)|listing gain"),
    ("Negatives", r"नेगेटिव|रिस्क(?!ी)|दिक्कत|\brisks?\b"),
    ("Positives", r"पॉ[जज़]़?िटिव|\bpositives?\b"),
)


def key_moments(segments: list[list], each: int = 3) -> list[dict]:
    out = []
    for label, pattern in MOMENTS:
        hits = [(t, m, text) for t, text in segments if (m := re.search(pattern, text, re.I))]
        for t, m, text in hits[:each]:
            lo, hi = max(0, m.start() - 70), min(len(text), m.end() + 110)
            quote = ("…" if lo else "") + text[lo:hi].strip() + ("…" if hi < len(text) else "")
            out.append({"label": label, "t": t, "quote": quote})
    return out


def transcript(video_id: str) -> list[list]:
    """Raises SourceError while captions are not generated yet (often an hour or so after upload)."""
    import yt_dlp
    if not re.fullmatch(r"[\w-]{11}", video_id):
        raise SourceError("bad video id")
    err = ""
    # Original-language captions first; asking for translations as well triggers rate limits.
    for langs in (["hi-orig", "en-orig"], ["hi", "en"]):
        with tempfile.TemporaryDirectory() as tmp:
            opts = dict(skip_download=True, writeautomaticsub=True, writesubtitles=True, quiet=True, noprogress=True,
                        no_warnings=True, subtitleslangs=langs, subtitlesformat="json3", cachedir=False,
                        ignore_no_formats_error=True, outtmpl=str(Path(tmp) / "v"))
            try:
                with yt_dlp.YoutubeDL(opts) as y:
                    y.download([f"https://www.youtube.com/watch?v={video_id}"])
            except yt_dlp.utils.DownloadError as e:
                err = str(e)[:150]
            for lang in langs:
                f = Path(tmp) / f"v.{lang}.json3"
                if f.exists():
                    return parse_captions(f.read_text())
    raise SourceError(f"captions not available yet {err}")
