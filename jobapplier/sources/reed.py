"""Reed.co.uk API (free key: https://www.reed.co.uk/developers/jobseeker)."""
from __future__ import annotations

import os

from ..models import Job
from ..util import html_to_text

NAME = "reed"
BASE = "https://www.reed.co.uk/api/1.0"


def enabled(cfg) -> bool:
    return bool(cfg.get("sources.reed.enabled") and os.environ.get("REED_API_KEY"))


def _auth():
    return (os.environ["REED_API_KEY"], "")


def fetch(cfg, http) -> list[Job]:
    s = cfg.get("search")
    jobs = []
    national = int(s.get("national_min_salary") or 0)
    for q, national_pass in [(q, n) for q in s.get("queries", []) for n in ([False, True] if national else [False])]:
        params = {"keywords": q, "resultsToTake": 100}
        if national_pass:
            params["minimumSalary"] = national
        elif s.get("location"):
            params["locationName"] = s["location"]
            params["distanceFromLocation"] = int(s.get("distance_miles", 20))
        data = http.get(f"{BASE}/search", params=params, auth=_auth()).json()
        for r in data.get("results", []):
            lo, hi = r.get("minimumSalary"), r.get("maximumSalary")
            salary = f"£{int(lo):,}–£{int(hi):,}" if lo and hi and lo != hi else (f"£{int(lo):,}" if lo else "")
            jobs.append(Job(
                source=NAME, external_id=str(r.get("jobId")), title=r.get("jobTitle", ""),
                company=r.get("employerName", ""), location=r.get("locationName", ""),
                url=r.get("jobUrl", ""), apply_url=r.get("jobUrl", ""),
                description=html_to_text(r.get("jobDescription", "")),
                posted=r.get("date", ""), salary=salary))
    return jobs


def hydrate(job: Job, http) -> Job:
    """Search results only carry a snippet; fetch the full description."""
    r = http.get(f"{BASE}/jobs/{job.external_id}", auth=_auth()).json()
    job.description = html_to_text(r.get("jobDescription", "")) or job.description
    job.apply_url = r.get("externalUrl") or r.get("jobUrl") or job.apply_url
    return job
