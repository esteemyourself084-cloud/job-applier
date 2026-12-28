"""Jobvite career sites (e.g. CDW): company names from jobs.jobvite.com/<company>."""
from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..models import Job
from .boards import entries, fetch_each, tag

NAME = "jobvite"
KEY = "sources.jobvite.boards"


def enabled(cfg) -> bool:
    return bool(entries(cfg, KEY))


def parse_list(html: str, company: str, base: str) -> list[Job]:
    soup = BeautifulSoup(html, "lxml")
    jobs, seen = [], set()
    for a in soup.select(f'a[href*="/{company}/job/"]'):
        href = urljoin(base, a.get("href", "")).split("?")[0].rstrip("/")
        jid = href.rsplit("/", 1)[-1]
        if href.endswith("/apply") or jid in seen:
            continue
        seen.add(jid)
        title = a.get_text(" ", strip=True)
        row = a.find_parent("tr") or a.find_parent("li") or a.parent
        loc_el = row.select_one('[class*="location"]') if row else None
        loc = loc_el.get_text(" ", strip=True) if loc_el else \
            (row.get_text(" ", strip=True).replace(title, "", 1).strip() if row else "")
        jobs.append(Job(source=NAME, external_id=f"{company}:{jid}", title=title, company=company.upper()
                        if len(company) <= 4 else company.title(), location=loc, url=href,
                        apply_url=href + "/apply"))
    return jobs


def fetch_board(b: dict, http) -> list[Job]:
    jobs = []
    base = f"https://jobs.jobvite.com/{b['name']}/jobs"
    for j in parse_list(http.get(base).text, b["name"], base):
        if b.get("display"):
            j.company = b["display"]
        jobs.append(tag(j, b))
    return jobs


def fetch(cfg, http, log=print) -> list[Job]:
    return fetch_each(cfg, KEY, NAME, fetch_board, http, log)
