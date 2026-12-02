"""Job discovery. Each source module exposes enabled(cfg) and fetch(cfg, http)."""
from __future__ import annotations

import datetime as dt

from ..models import Job
from ..util import parse_date
from . import adzuna, greenhouse, lever, reed, webpage

SOURCES = [adzuna, reed, greenhouse, lever]


def title_matches(title: str, queries: list[str]) -> bool:
    t = title.lower()
    return not queries or any(all(w in t for w in q.lower().split()) for q in queries)


def passes_filters(job: Job, cfg, board_source: bool = False) -> bool:
    s = cfg.get("search")
    t = job.title.lower()
    if any(k.lower() in t for k in s.get("exclude_title_keywords", [])):
        return False
    if s.get("max_age_days"):
        d = parse_date(job.posted)
        if d and (dt.date.today() - d).days > int(s["max_age_days"]):
            return False
    if board_source:  # company boards return every role, so filter by title/location here
        if not title_matches(job.title, s.get("queries", [])):
            return False
        allowed = [a.lower() for a in s.get("allowed_locations", [])]
        if allowed and not any(a in job.location.lower() for a in allowed):
            return False
    return True


def fetch_all(cfg, http, log=print) -> list[Job]:
    jobs: list[Job] = []
    for src in SOURCES:
        if not src.enabled(cfg):
            continue
        try:
            found = src.fetch(cfg, http)
        except Exception as e:
            log(f"  ! {src.NAME}: {e}")
            continue
        board = src in (greenhouse, lever)
        kept = [j for j in found if passes_filters(j, cfg, board_source=board)]
        log(f"  {src.NAME}: {len(found)} found, {len(kept)} after filters")
        jobs.extend(kept)
    return jobs


def hydrate(job: Job, cfg, http) -> Job:
    """Make sure we have the full description before matching/tailoring."""
    if job.source == "reed":
        try:
            return reed.hydrate(job, http)
        except Exception:
            return job
    if len(job.description) < 600 and job.url and job.source != "web":
        try:
            full = webpage.fetch(job.url, cfg, http, browser_fallback=False)
            if len(full.description) > len(job.description):
                job.description = full.description
        except Exception:
            pass
    return job
