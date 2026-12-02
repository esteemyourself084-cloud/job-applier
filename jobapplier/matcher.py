"""Score how well a job fits the candidate before spending effort tailoring."""
from __future__ import annotations

import json

from .models import Job
from .profile import Profile

SYSTEM = """You are an experienced technical recruiter screening jobs FOR a candidate.
Judge honestly how well the job fits the candidate's real experience and stated preferences.
Be strict about hard requirements (years of experience, mandatory certifications,
security clearance, right-to-work/visa, location/on-site rules, language).
Do not reward the candidate for skills they don't have."""

USER = """CANDIDATE MASTER CV (JSON):
{cv}

CANDIDATE PREFERENCES:
{prefs}

JOB:
{job}

Return JSON:
{{
  "score": <0-100 overall fit>,
  "seniority_fit": "under" | "good" | "over",
  "must_haves_met": [short strings],
  "must_haves_missing": [short strings],
  "deal_breakers": [any preference/deal-breaker violations or hard blockers],
  "summary": "<one sentence>"
}}"""


def score(job: Job, profile: Profile, llm, cfg) -> dict:
    prefs = dict(cfg.get("preferences"))
    prefs["location"] = cfg.get("search.location")
    prefs["distance_miles"] = cfg.get("search.distance_miles")
    r = llm.json(SYSTEM, USER.format(cv=profile.compact(), prefs=json.dumps(prefs), job=job.as_prompt()),
                 max_tokens=1200)
    if not isinstance(r, dict):
        r = {}
    try:
        r["score"] = max(0, min(100, float(r.get("score", 0))))
    except (TypeError, ValueError):
        r["score"] = 0.0
    for k in ("must_haves_met", "must_haves_missing", "deal_breakers"):
        r[k] = [str(x) for x in (r.get(k) or [])]
    return r


def decide(match: dict, cfg) -> str:
    if match.get("deal_breakers"):
        return "skipped"
    return "matched" if match["score"] >= float(cfg.get("matching.min_score", 65)) else "skipped"
