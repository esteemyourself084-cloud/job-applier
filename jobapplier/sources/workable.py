"""Workable job boards: account names from apply.workable.com/<account>."""
from __future__ import annotations

from ..models import Job
from ..util import html_to_text
from .boards import entries, fetch_each, tag

NAME = "workable"
KEY = "sources.workable.boards"


def enabled(cfg) -> bool:
    return bool(entries(cfg, KEY))


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    data = http.get(f"https://apply.workable.com/api/v1/widget/accounts/{b['name']}",
                    params={"details": "true"}).json()
    for r in data.get("jobs", []):
        loc = ", ".join(x for x in (r.get("city"), r.get("state"), r.get("country")) if x)
        if r.get("telecommuting"):
            loc = f"{loc} / Remote" if loc else "Remote"
        url = r.get("url") or f"https://apply.workable.com/{b['name']}/j/{r.get('shortcode')}/"
        jobs.append(tag(Job(
            source=NAME, external_id=f"{b['name']}:{r.get('shortcode')}", title=r.get("title", ""),
            company=data.get("name") or b["name"], location=loc, url=url,
            apply_url=r.get("application_url") or url,
            description=html_to_text(r.get("description", "")),
            posted=r.get("published_on") or r.get("created_at", "")), b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, KEY, NAME, fetch_board, http, log)
