"""Recruitee career sites: <company>.recruitee.com."""
from __future__ import annotations

from ..models import Job
from ..util import html_to_text
from .boards import entries, fetch_each, tag

NAME = "recruitee"
KEY = "sources.recruitee.boards"


def enabled(cfg) -> bool:
    return bool(entries(cfg, KEY))


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    data = http.get(f"https://{b['name']}.recruitee.com/api/offers/").json()
    for r in data.get("offers", []):
        loc = r.get("location") or ", ".join(x for x in (r.get("city"), r.get("country")) if x)
        if r.get("remote") and "remote" not in loc.lower():
            loc = f"{loc} / Remote" if loc else "Remote"
        sal = r.get("salary") or {}
        salary = ""
        if sal.get("max") or sal.get("min"):
            salary = f"{sal.get('currency', '')} {sal.get('min') or ''}-{sal.get('max') or ''} {sal.get('period', '')}".strip()
        url = r.get("careers_url", "")
        jobs.append(tag(Job(
            source=NAME, external_id=f"{b['name']}:{r.get('id')}", title=r.get("title", ""),
            company=r.get("company_name") or b.get("display") or b["name"], location=loc, url=url,
            apply_url=r.get("careers_apply_url") or url, salary=salary,
            description="\n\n".join(html_to_text(r.get(k, "")) for k in ("description", "requirements") if r.get(k)),
            posted=r.get("published_at", "")), b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, KEY, NAME, fetch_board, http, log)
