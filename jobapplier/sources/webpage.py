"""Import any single job page by URL (LinkedIn, Indeed, company sites...).

Most job sites embed schema.org JobPosting JSON-LD for Google Jobs, which gives
clean title/company/location/description. If the plain HTTP fetch is blocked or
empty, we fall back to rendering the page in your own logged-in browser profile."""
from __future__ import annotations

import json

from bs4 import BeautifulSoup

from ..models import Job
from ..util import clean_url, host, html_to_text

NAME = "web"


def _find_posting(obj):
    if isinstance(obj, list):
        for x in obj:
            r = _find_posting(x)
            if r:
                return r
    elif isinstance(obj, dict):
        t = obj.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            return obj
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in obj:
                r = _find_posting(obj[k])
                if r:
                    return r
    return None


def _name(x) -> str:
    if isinstance(x, dict):
        return x.get("name", "") or ""
    if isinstance(x, list):
        return _name(x[0]) if x else ""
    return str(x or "")


def _location(p: dict) -> str:
    if str(p.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        return "Remote"
    locs = p.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    out = []
    for loc in locs:
        a = (loc or {}).get("address", {}) if isinstance(loc, dict) else {}
        if isinstance(a, str):
            out.append(a)
            continue
        bits = [a.get("addressLocality"), a.get("addressRegion"), _name(a.get("addressCountry"))]
        s = ", ".join(b for b in bits if b)
        if s and s not in out:
            out.append(s)
    return " / ".join(out)


def _salary(p: dict) -> str:
    bs = p.get("baseSalary")
    if not isinstance(bs, dict):
        return ""
    v = bs.get("value", {})
    cur = bs.get("currency", "")
    if isinstance(v, dict):
        lo, hi = v.get("minValue"), v.get("maxValue")
        unit = v.get("unitText", "")
        if lo and hi:
            return f"{cur} {lo}–{hi} {unit}".strip()
        if v.get("value"):
            return f"{cur} {v['value']} {unit}".strip()
    return ""


def parse_html(html: str, url: str) -> Job:
    soup = BeautifulSoup(html, "lxml")
    posting = None
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            posting = _find_posting(json.loads(s.string or s.get_text() or "{}"))
        except (json.JSONDecodeError, TypeError):
            continue
        if posting:
            break
    url = clean_url(url)
    if posting:
        return Job(source=NAME, external_id=url, url=url,
                   title=html_to_text(posting.get("title", "")),
                   company=_name(posting.get("hiringOrganization")) or host(url),
                   location=_location(posting),
                   description=html_to_text(posting.get("description", "")),
                   posted=str(posting.get("datePosted", "")), salary=_salary(posting),
                   apply_url=url)
    # Fallback: page title + main text
    def meta(prop):
        m = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return (m.get("content") or "").strip() if m else ""
    title = meta("og:title") or (soup.title.get_text(strip=True) if soup.title else "")
    main = (soup.select_one(".jv-job-detail-description, .job-description, #job-description, "
                            "[class*='jobDescription'], [data-automation-id='jobPostingDescription']")
            or soup.find("main") or soup.find("article") or soup.body or soup)
    return Job(source=NAME, external_id=url, url=url, apply_url=url, title=title,
               company=meta("og:site_name") or host(url),
               description=html_to_text(str(main))[:15000])


def fetch(url: str, cfg, http, browser_fallback: bool = True) -> Job:
    job, err = None, None
    try:
        job = parse_html(http.get(url).text, url)
    except Exception as e:
        err = e
    if (job is None or len(job.description) < 300) and browser_fallback:
        from ..browser import page_html
        job = parse_html(page_html(url, cfg), url)
    if job is None:
        raise err or RuntimeError(f"Could not read {url}")
    return job
