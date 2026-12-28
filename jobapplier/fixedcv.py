"""Fixed CVs: instead of the AI writing a new CV for every job, pick one of your
ready-made versions (e.g. IT Support or DevOps) by the job title. Every version is
built from cv.master.json - a version can only reorder it, and change the headline,
the profile paragraph and the cover letter, which you write yourself in
cv.variants.json. Nothing is invented, and no AI is needed, so it's instant."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .matcher import target_role_hit
from .tailor import Tailored


def load(cfg) -> list[dict]:
    f = Path(cfg.home) / "cv.variants.json"
    if not f.exists():
        raise FileNotFoundError(f"cv.mode is 'fixed' but {f} doesn't exist")
    data = json.loads(f.read_text("utf-8"))
    return data["variants"] if isinstance(data, dict) else data


def pick(title: str, variants: list[dict]) -> dict:
    """The first version whose job titles match this job; otherwise the last one."""
    for v in variants:
        if v.get("match_titles") and target_role_hit(title or "", v["match_titles"]):
            return v
    return variants[-1]


def _order(items: list, key, wanted: list[str]) -> list:
    rank = {w.lower(): i for i, w in enumerate(wanted or [])}
    return sorted(items, key=lambda x: rank.get(str(key(x)).lower(), len(rank)))


def build(job, profile, cfg) -> Tailored:
    v = pick(job.title, load(cfg))
    cv = copy.deepcopy(profile.cv)
    cv["headline"] = v.get("headline") or cv.get("basics", {}).get("headline", "")
    if v.get("summary"):
        cv["summary"] = v["summary"]
    if v.get("skills_order"):
        skills = cv.get("skills") or {}
        cv["skills"] = {k: skills[k] for k in _order(list(skills), lambda k: k, v["skills_order"])}
    if v.get("projects_order"):
        cv["projects"] = _order(cv.get("projects") or [], lambda p: p.get("id"), v["projects_order"])
    letter = ""
    if v.get("letter"):
        b = cv.get("basics", {})
        letter = v["letter"].format(title=job.title or "this", company=job.company or "your company",
                                    name=b.get("name", ""), email=b.get("email", ""), phone=b.get("phone", ""))
    return Tailored(cv=cv, letter=letter, report={"mode": "fixed CV", "version": v.get("name", "")})
