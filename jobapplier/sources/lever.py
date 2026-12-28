"""Lever public postings: list company slugs (the 'acme' in jobs.lever.co/acme)."""
from __future__ import annotations

from ..models import Job
from ..util import html_to_text
from .boards import entries, fetch_each, tag

NAME = "lever"


def enabled(cfg) -> bool:
    return bool(entries(cfg, "sources.lever.companies"))


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    co = b["name"]
    data = http.get(f"https://api.lever.co/v0/postings/{co}", params={"mode": "json"}).json()
    for r in data:
        parts = [r.get("descriptionPlain") or html_to_text(r.get("description", ""))]
        for lst in r.get("lists", []) or []:
            parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content', ''))}")
        parts.append(r.get("additionalPlain") or "")
        url = r.get("hostedUrl", "")
        jobs.append(tag(Job(
            source=NAME, external_id=f"{co}:{r.get('id')}", title=r.get("text", ""),
            company=co, location=(r.get("categories") or {}).get("location", "") or "",
            url=url, apply_url=r.get("applyUrl") or (url + "/apply" if url else ""),
            description="\n\n".join(p for p in parts if p).strip(),
            posted=str(r.get("createdAt", ""))), b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, "sources.lever.companies", NAME, fetch_board, http, log)
