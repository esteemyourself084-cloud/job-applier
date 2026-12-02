"""Greenhouse public job boards: list the board tokens of companies you like
(the 'monzo' in boards.greenhouse.io/monzo)."""
from __future__ import annotations

import html

from ..models import Job
from ..util import html_to_text

NAME = "greenhouse"


def enabled(cfg) -> bool:
    return bool(cfg.get("sources.greenhouse.boards"))


def fetch(cfg, http) -> list[Job]:
    jobs = []
    for board in cfg.get("sources.greenhouse.boards", []):
        data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                        params={"content": "true"}).json()
        for r in data.get("jobs", []):
            url = r.get("absolute_url", "")
            jobs.append(Job(
                source=NAME, external_id=f"{board}:{r.get('id')}", title=r.get("title", ""),
                company=(r.get("company_name") or board).strip(),
                location=(r.get("location") or {}).get("name", ""),
                url=url, apply_url=url,
                description=html_to_text(html.unescape(r.get("content", ""))),
                posted=r.get("updated_at", "")))
    return jobs
