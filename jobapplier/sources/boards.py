"""Shared helpers for company job-board sources.

Each board can be a plain name ("monzo") or a table with its own filters:
  { name = "cdw", locations = ["Peterborough"], all_titles = true }
all_titles = true applies to every role at that company in those locations (the
matcher still skips poor fits), not just ones matching search.queries.
titles = ["tech support"] adds title searches for that company only."""
from __future__ import annotations


def entries(cfg, key: str) -> list[dict]:
    out = []
    for b in cfg.get(key, []) or []:
        if isinstance(b, str):
            out.append({"name": b})
        elif isinstance(b, dict) and b.get("name"):
            out.append(dict(b))
    return out


def fetch_each(cfg, key: str, name: str, fetch_board, http, log=print) -> list:
    """Fetch every board on its own, so one that's gone (or misspelt) doesn't lose the others."""
    jobs = []
    for b in entries(cfg, key):
        try:
            jobs.extend(fetch_board(b, http))
        except Exception as e:
            log(f"  ! {name}: skipped '{b['name']}': {e}")
    return jobs


def tag(job, board: dict):
    job.extra["board"] = {k: v for k, v in board.items() if k in ("name", "locations", "all_titles", "titles", "region")}
    return job
