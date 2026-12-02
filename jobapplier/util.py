"""Small shared helpers: hashing, slugs, HTML->text, HTTP, dates."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

BLOCK_TAGS = ["p", "div", "br", "li", "ul", "ol", "tr", "section", "article",
              "h1", "h2", "h3", "h4", "h5", "h6", "header", "footer"]


def sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def slugify(s: str, n: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s or "").strip("-").lower()
    return s[:n].strip("-") or "x"


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    return dt.date.today().isoformat()


def html_to_text(h: str) -> str:
    """Convert job-description HTML to readable plain text (keeps bullets)."""
    if not h:
        return ""
    if "<" not in h:
        return _squash(h)
    soup = BeautifulSoup(h, "lxml")
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    for li in soup.find_all("li"):
        li.insert(0, "- ")
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    return _squash(soup.get_text(""))


def _squash(text: str) -> str:
    lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.splitlines()]
    out, blank = [], False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return "\n".join(out).strip()


def norm_words(s: str) -> str:
    return re.sub(r"\W+", " ", (s or "").lower()).strip()


def fingerprint(company: str, title: str, location: str) -> str:
    loc = (location or "").split(",")[0]
    return sha("|".join(norm_words(x) for x in (company, title, loc)))[:16]


TRACKING = re.compile(r"^(utm_|trk|trackingid|refid|from|src|source|ref|position|pagenum|eboid|origin)", re.I)


def clean_url(url: str) -> str:
    """Strip tracking parameters so the same job isn't stored twice."""
    try:
        p = urlparse(url.strip())
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
        return urlunparse(p._replace(query=urlencode(q), fragment=""))
    except Exception:
        return url


def host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def parse_date(s: str) -> dt.date | None:
    if not s:
        return None
    s = s.strip()
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    try:  # epoch milliseconds (Lever)
        return dt.datetime.fromtimestamp(int(s) / 1000, dt.timezone.utc).date()
    except (ValueError, OSError):
        return None


class HTTP:
    """Thin requests wrapper with retries. Sources take any object with .get()."""

    def __init__(self, retries: int = 2, timeout: int = 30):
        import requests
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"})
        self.retries, self.timeout = retries, timeout

    def get(self, url, **kw):
        kw.setdefault("timeout", self.timeout)
        last = None
        for attempt in range(self.retries + 1):
            try:
                r = self.s.get(url, **kw)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r
            except Exception as e:  # network errors
                last = e
                if attempt < self.retries:
                    time.sleep(2 * (attempt + 1))
        raise last
