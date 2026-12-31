"""SmartRecruiters: company identifiers from jobs.smartrecruiters.com/<Company>."""
from __future__ import annotations

from ..models import Job
from ..util import html_to_text
from .boards import entries, fetch_each, tag

NAME = "smartrecruiters"
KEY = "sources.smartrecruiters.boards"
API = "https://api.smartrecruiters.com/v1/companies"
PAGE, MAX_PAGES = 100, 5


def enabled(cfg) -> bool:
    return bool(entries(cfg, KEY))


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    # country = "gb" asks for UK jobs only: big employers list thousands worldwide, 100 to a page
    params = {"limit": PAGE, **({"country": b["country"]} if b.get("country") else {})}
    rows = []
    for page in range(MAX_PAGES):
        data = http.get(f"{API}/{b['name']}/postings", params={**params, "offset": page * PAGE}).json()
        rows += data.get("content", [])
        if len(rows) >= data.get("totalFound", 0) or not data.get("content"):
            break
    for r in rows:
        l = r.get("location") or {}
        loc = ", ".join(x for x in (l.get("city"), l.get("region"), l.get("country")) if x)
        if l.get("remote"):
            loc = f"{loc} / Remote" if loc else "Remote"
        url = f"https://jobs.smartrecruiters.com/{b['name']}/{r.get('id')}"
        jobs.append(tag(Job(
            source=NAME, external_id=f"{b['name']}:{r.get('id')}", title=r.get("name", ""),
            company=(r.get("company") or {}).get("name") or b["name"], location=loc,
            url=url, apply_url=url, posted=r.get("releasedDate", ""),
            extra={"sr_id": r.get("id"), "sr_company": b["name"]}), b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, KEY, NAME, fetch_board, http, log)


def hydrate(job: Job, http) -> Job:
    r = http.get(f"{API}/{job.extra['sr_company']}/postings/{job.extra['sr_id']}").json()
    secs = ((r.get("jobAd") or {}).get("sections") or {})
    parts = [f"{(s or {}).get('title', '')}\n{html_to_text((s or {}).get('text', ''))}" for s in secs.values()]
    job.description = "\n\n".join(p.strip() for p in parts if p.strip()) or job.description
    job.apply_url = r.get("applyUrl") or job.apply_url
    return job
