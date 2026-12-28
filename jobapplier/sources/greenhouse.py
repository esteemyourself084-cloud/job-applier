"""Greenhouse public job boards: list the board tokens of companies you like
(the 'monzo' in boards.greenhouse.io/monzo)."""
from __future__ import annotations

import html

from ..models import Job
from ..util import html_to_text
from .boards import entries, tag

NAME = "greenhouse"


def enabled(cfg) -> bool:
    return bool(entries(cfg, "sources.greenhouse.boards"))


def fetch(cfg, http) -> list[Job]:
    jobs = []
    for b in entries(cfg, "sources.greenhouse.boards"):
        board = b["name"]
        api = "boards-api.eu.greenhouse.io" if b.get("region") == "eu" else "boards-api.greenhouse.io"
        data = http.get(f"https://{api}/v1/boards/{board}/jobs",
                        params={"content": "true"}).json()
        for r in data.get("jobs", []):
            url = r.get("absolute_url", "")
            jobs.append(tag(Job(
                source=NAME, external_id=f"{board}:{r.get('id')}", title=r.get("title", ""),
                company=(r.get("company_name") or board).strip(),
                location=(r.get("location") or {}).get("name", ""),
                url=url, apply_url=url,
                description=html_to_text(html.unescape(r.get("content", ""))),
                posted=r.get("updated_at", "")), b))
    return jobs
