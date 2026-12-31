"""Ashby job boards: company slugs from jobs.ashbyhq.com/<slug>."""
from __future__ import annotations

from ..models import Job
from ..util import html_to_text
from .boards import entries, fetch_each, tag

NAME = "ashby"
KEY = "sources.ashby.boards"


def enabled(cfg) -> bool:
    return bool(entries(cfg, KEY))


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    data = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{b['name']}",
                    params={"includeCompensation": "true"}).json()
    for r in data.get("jobs", []):
        if r.get("isListed") is False:
            continue
        locs = [r.get("location") or ""] + [(s or {}).get("location", "") for s in r.get("secondaryLocations") or []]
        if r.get("isRemote") and "remote" not in " ".join(locs).lower():
            locs.append("Remote")
        comp = (r.get("compensation") or {}).get("compensationTierSummary") or ""
        jobs.append(tag(Job(
            source=NAME, external_id=f"{b['name']}:{r.get('id')}", title=r.get("title", ""),
            company=b.get("display") or b["name"], location=" / ".join(l for l in locs if l),
            url=r.get("jobUrl", ""), apply_url=r.get("applyUrl") or r.get("jobUrl", ""),
            description=r.get("descriptionPlain") or html_to_text(r.get("descriptionHtml", "")),
            posted=r.get("publishedAt", ""), salary=comp), b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, KEY, NAME, fetch_board, http, log)
