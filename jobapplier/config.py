"""Workspace + config loading. A workspace is a folder holding config.toml,
cv.master.json, answers.json, the jobs database and generated CVs."""
from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path

DEFAULTS = {
    "search": {
        "queries": [],
        "location": "",
        "distance_miles": 20,
        "max_age_days": 14,
        "exclude_title_keywords": [],
        "allowed_locations": [],   # substring filter for company boards; empty = any
    },
    "preferences": {
        "target_roles": [],
        "min_salary": 0,
        "deal_breakers": [],
        "notes": "",
    },
    "sources": {
        "adzuna": {"enabled": True, "country": "gb"},
        "reed": {"enabled": True},
        "greenhouse": {"boards": []},
        "lever": {"companies": []},
        "ashby": {"boards": []},
        "workable": {"boards": []},
        "smartrecruiters": {"boards": []},
        "jobvite": {"boards": []},
        "recruitee": {"boards": []},
    },
    "matching": {"min_score": 65},
    "tailoring": {"max_bullets_per_role": 5, "max_projects": 3, "cover_letter": True},
    "apply": {
        "mode": "assist",          # assist = you press submit; auto = may submit on allowed hosts
        "auto_approve_min_score": 0,   # 0 = use matching.min_score
        "daily_cap": 10,
        "delay_seconds": [30, 90],
        "auto_submit_hosts": ["boards.greenhouse.io", "job-boards.greenhouse.io",
                              "jobs.lever.co", "jobs.ashbyhq.com", "apply.workable.com"],
        # Sites that ban automated applying or block it. The tool never fills these in; it
        # puts their jobs on your `jobapplier todo` list instead.
        "hand_only_hosts": ["totaljobs.com", "cwjobs.co.uk", "jobsite.co.uk", "caterer.com", "nijobs.com",
                            "cv-library.co.uk", "linkedin.com", "indeed.com", "indeed.co.uk"],
        "allow_generated_answers_in_auto": False,
        "eeo_policy": "decline",   # decline = pick "prefer not to say" where offered
    },
    "browser": {
        "headless": False,
        "profile_dir": ".browser-profile",
        "channel": "chrome",
        "executable_path": "",
        "no_sandbox": False,
    },
    "tracker": {"url": ""},    # empty = off
    "llm": {"provider": "anthropic", "model": "claude-sonnet-5-5", "max_tokens": 4096,
            "ollama_url": "http://localhost:11434", "num_ctx": 16384},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, data: dict, home: Path):
        self.data = _merge(DEFAULTS, data)
        self.home = Path(home).resolve()

    @classmethod
    def load(cls, home: str | os.PathLike | None = None) -> "Config":
        home = Path(home or os.environ.get("JOBAPPLIER_HOME") or os.getcwd())
        f = home / "config.toml"
        data = tomllib.loads(f.read_text("utf-8")) if f.exists() else {}
        return cls(data, home)

    def get(self, path: str, default=None):
        cur = self.data
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def set(self, path: str, value):
        cur = self.data
        parts = path.split(".")
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = value

    # paths
    @property
    def db_path(self) -> Path:
        return self.home / "jobs.db"

    @property
    def out_dir(self) -> Path:
        return self.home / "out"

    @property
    def cv_path(self) -> Path:
        return self.home / "cv.master.json"

    @property
    def answers_path(self) -> Path:
        return self.home / "answers.json"

    @property
    def browser_profile(self) -> Path:
        p = Path(self.get("browser.profile_dir"))
        return p if p.is_absolute() else self.home / p
