"""Score how well a job fits the candidate before spending effort tailoring."""
from __future__ import annotations

import json
import re

from .models import Job
from .profile import Profile

SYSTEM = """You are an experienced technical recruiter screening jobs FOR a candidate.
Judge honestly how well the job fits the candidate's real experience and stated preferences.
Be strict about hard requirements (years of experience, mandatory certifications,
security clearance, right-to-work/visa, location/on-site rules, language).
Do not reward the candidate for skills they don't have.

The candidate's TARGET ROLES are every kind of job they want, not only the job title
on their CV. A job that matches any target role is a wanted role: score it on whether
the candidate can do it and meets its hard requirements. Never lower the score because
the role is more junior than the CV headline, is a different job family from the
headline (e.g. IT support for someone with a DevOps headline), or "doesn't use"
skills the candidate has. Transferable skills (Linux, Windows, scripting, networking,
cloud, troubleshooting, customer service) count as evidence for support roles."""

USER = """CANDIDATE MASTER CV (JSON):
{cv}

CANDIDATE PREFERENCES:
{prefs}
{role_note}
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


def score(job: Job, profile: Profile, llm, cfg, pay_note: str = "") -> dict:
    prefs = dict(cfg.get("preferences"))
    if pay_note:
        prefs["pay_requirement"] = (pay_note + ". If the advert makes clear the pay is below this "
                                    "(e.g. entry-level band, apprenticeship, minimum wage), list it in deal_breakers.")
    prefs["home"] = cfg.get("search.location")
    if cfg.get("location_rules"):
        prefs["acceptable_locations"] = [{"places": r.get("places"), "min_salary_gbp": r.get("min_salary_gbp", 0)}
                                         for r in cfg.get("location_rules")]
        prefs["location_note"] = "Locations above are already checked; do not penalise the job for its location."
    role = target_role_hit(job.title, prefs.get("target_roles") or [])
    role_note = (f"\nThis job's title matches the candidate's target role \"{role}\". It is a role they "
                 "want: judge only whether they can do it and meet its hard requirements.\n") if role else ""
    r = llm.json(SYSTEM, USER.format(cv=profile.compact(), prefs=json.dumps(prefs), role_note=role_note,
                                     job=job.as_prompt()), max_tokens=1200)
    if not isinstance(r, dict):
        r = {}
    try:
        r["score"] = max(0, min(100, float(r.get("score", 0))))
    except (TypeError, ValueError):
        r["score"] = 0.0
    for k in ("must_haves_met", "must_haves_missing", "deal_breakers"):
        r[k] = [str(x) for x in (r.get(k) or [])]
    return r


# Pay-to-train schemes and "career change" courses advertised as jobs: the same advert is
# posted dozens of times (one per town) and leads to a sales call, not a job.
TRAINING_SCHEME_RX = re.compile(
    r"practicum|no experience (needed|necessary|required)|(full )?training provided|placement programme|"
    r"career change|traineeship|bootcamp|training course|course provider|get qualified|study (and|&) earn", re.I)


def training_scheme(title: str) -> bool:
    return bool(TRAINING_SCHEME_RX.search(title or ""))


_STOP = {"engineer", "analyst", "specialist", "officer", "technician", "junior", "senior", "the", "and", "of"}


def target_role_hit(title: str, target_roles: list[str]) -> str:
    """Return the first target role whose key words all appear in the job title.
    "IT Support" matches "2nd Line IT Support Analyst"; "1st/2nd/first/second Line Support"
    matches "First Line Support Engineer"; "Customer Support Advisor" matches neither."""
    words_in_title = set(re.sub(r"[^a-z0-9]+", " ", title.lower()).split())
    for role in target_roles:
        groups = [set(w.split("/")) for w in re.sub(r"[^a-z0-9/]+", " ", role.lower()).split()]
        key = [g for g in groups if not g <= _STOP] or groups
        if key and all(g & words_in_title for g in key):
            return role
    return ""


# Deal-breakers the model reports that really do rule a job out. Location and pay are
# already checked in code (locations.check) before scoring, and experience/seniority is
# what the score is for, so a small-model "deal-breaker" like "candidate is junior" or
# "job is in Glasgow" must not veto a job on its own.
HARD_BLOCKER = re.compile(
    r"clearance|\bsc\b(?!-)|\bdv\b|vetting|visa|sponsor|right to work|nationalit|citizen|"
    r"language|speak|speaking|bilingual|fluent|mandarin|spanish|french|german|polish|"
    r"apprentice|self-funded|pay-to-train|paid training|training (course|programme|program)|traineeship|"
    r"bootcamp|course fee|driving licen[cs]e|driver'?s licen[cs]e|own (car|vehicle|transport)|"
    r"salary|\bpay\b|wage|£|minimum wage", re.I)
_DB_STOP = {"requires", "required", "require", "active", "security", "more", "than", "fully", "away",
            "miles", "the", "and", "with", "role", "roles", "job", "jobs", "any", "must"}


def _key_terms(phrase: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9/]+", phrase.lower()) if len(w) > 1 and w not in _DB_STOP]


def hard_deal_breakers(match: dict, cfg) -> list[str]:
    """The model's deal-breakers that should still skip the job: ones naming your own
    configured deal-breakers, and hard blockers (clearance, visa, a language you don't
    speak, a driving licence, apprenticeships and pay-to-train schemes, pay stated below
    your minimum)."""
    mine = [_key_terms(d) for d in (cfg.get("preferences.deal_breakers") or [])]
    hard = []
    for d in match.get("deal_breakers") or []:
        t = str(d).lower()
        own = any(terms and any(re.search(rf"\b{re.escape(w)}", t) for w in terms) for terms in mine)
        hit = own or bool(HARD_BLOCKER.search(t))
        pay_only = re.search(r"salary|\bpay\b|wage|£", t) and not re.search(
            r"clearance|visa|sponsor|language|licen|apprentice|train", t)
        # Stated pay is already checked against your minimum in code (locations.check), and
        # small models misread day rates, so only keep pay complaints about minimum-wage jobs.
        if hit and pay_only and not re.search(r"minimum wage|living wage", t):
            hit = False
        if hit:
            hard.append(str(d))
    return hard


def decide(match: dict, cfg) -> str:
    if hard_deal_breakers(match, cfg):
        return "skipped"
    return "matched" if match["score"] >= float(cfg.get("matching.min_score", 65)) else "skipped"
