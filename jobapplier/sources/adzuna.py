"""Adzuna API (free key: https://developer.adzuna.com). Aggregates most UK boards,
including many listings that also appear on Indeed, Totaljobs, CV-Library etc."""
from __future__ import annotations

import os

from ..models import Job
from ..util import html_to_text

NAME = "adzuna"


def enabled(cfg) -> bool:
    return bool(cfg.get("sources.adzuna.enabled") and os.environ.get("ADZUNA_APP_ID")
                and os.environ.get("ADZUNA_APP_KEY"))


def fetch(cfg, http) -> list[Job]:
    country = cfg.get("sources.adzuna.country", "gb")
    s = cfg.get("search")
    jobs = []
    national = int(s.get("national_min_salary") or 0)
    for q, national_pass in [(q, n) for q in s.get("queries", []) for n in ([False, True] if national else [False])]:
        params = {"app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"],
                  "what": q, "results_per_page": 50, "sort_by": "date"}
        if national_pass:
            params["salary_min"] = national
        elif s.get("location"):
            params["where"] = s["location"]
            params["distance"] = int(float(s.get("distance_miles", 20)) * 1.609)
        if s.get("max_age_days"):
            params["max_days_old"] = s["max_age_days"]
        data = http.get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/1", params=params).json()
        for r in data.get("results", []):
            lo, hi = r.get("salary_min"), r.get("salary_max")
            salary = f"£{int(lo):,}–£{int(hi):,}" if lo and hi and lo != hi else (f"£{int(lo):,}" if lo else "")
            jobs.append(Job(
                source=NAME, external_id=str(r.get("id")),
                title=html_to_text(r.get("title", "")),
                company=(r.get("company") or {}).get("display_name", ""),
                location=(r.get("location") or {}).get("display_name", ""),
                url=r.get("redirect_url", ""), apply_url=r.get("redirect_url", ""),
                description=html_to_text(r.get("description", "")),
                posted=r.get("created", ""), salary=salary))
    return jobs
