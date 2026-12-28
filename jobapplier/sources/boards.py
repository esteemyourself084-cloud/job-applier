"""Shared helpers for company job-board sources.

Each board can be a plain name ("monzo") or a table with its own filters:
  { name = "cdw", locations = ["Peterborough"], all_titles = true }
all_titles = true applies to every role at that company in those locations (the
matcher still skips poor fits), not just ones matching search.queries."""
from __future__ import annotations


def entries(cfg, key: str) -> list[dict]:
    out = []
    for b in cfg.get(key, []) or []:
        if isinstance(b, str):
            out.append({"name": b})
        elif isinstance(b, dict) and b.get("name"):
            out.append(dict(b))
    return out


def tag(job, board: dict):
    job.extra["board"] = {k: v for k, v in board.items() if k in ("name", "locations", "all_titles", "region")}
    return job
