"""A web page of the best jobs the tool can't finish: sites that ban bots, human checks,
sign-ins. You open each link in your own browser, apply, then run `jobapplier done <id>`."""
from __future__ import annotations

import datetime as dt
from html import escape
from pathlib import Path

from .util import norm_words

STATUSES = ["by_hand", "needs_manual", "prefilled"]


def reason(attempt) -> str:
    """Why the tool stopped, in a few words."""
    notes = (attempt["notes"] if attempt else "") or ""
    if attempt and attempt["result"] == "unconfirmed":
        return "May have been sent already: check before applying"
    for text, words in (("doesn't allow automated", "This site doesn't allow bots"),
                        ("CAPTCHA", "Asks you to prove you're human"),
                        ("blocked the automated", "The site blocked the tool"),
                        ("log in", "Needs you to sign in"), ("sign in", "Needs you to sign in"),
                        ("no application form", "The tool found no form"),
                        ("doesn't look like an application", "The tool found no form"),
                        ("unanswered", "Has a question only you can answer")):
        if text in notes:
            return words
    return "Needs you to finish it" if notes else "This site doesn't allow bots"


def rows(app, min_score: float, days: int) -> list[dict]:
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    out, seen = [], set()
    for row in app.db.list(STATUSES):   # best score first
        key = (norm_words(row["company"]), norm_words(row["title"]))
        if (row["score"] or 0) < min_score or (row["created"] or "") < since or key in seen or app.already_applied(row):
            continue
        seen.add(key)
        job = app.db.job(row)
        out.append({"id": row["id"][:8], "job": job, "score": row["score"], "dir": row["out_dir"],
                    "found": (row["created"] or "")[:10], "why": reason(app.db.last_attempt(row["id"]))})
    return out


CSS = """body{font:16px/1.5 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1d2433;background:#fff}
li{border-top:1px solid #d9dee8;padding:.9rem 0;list-style:none}ol{padding:0}a{color:#0b57d0;font-weight:600}
small{color:#566074}code{background:#eef1f6;padding:.1rem .4rem;border-radius:4px}
@media(prefers-color-scheme:dark){body{background:#14171d;color:#e6e9ef}a{color:#8ab4f8}small{color:#a4adbd}
li{border-color:#333a47}code{background:#232833}}"""


def write(app, min_score: float = 65, days: int = 14) -> tuple[Path, int]:
    items = rows(app, min_score, days)
    lis = []
    for r in items:
        j = r["job"]
        url = j.target_url if j.target_url.startswith(("https://", "http://")) else ""
        title = escape(j.title)
        link = f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{title}</a>' if url else title
        cv = f'<a href="{escape(Path(r["dir"]).as_uri())}">CV and letter</a> · ' if r["dir"] and Path(r["dir"]).is_absolute() else ""
        facts = " · ".join(escape(x) for x in (j.location, j.salary, f"found {r['found']}") if x)
        lis.append(f"<li>{link} at {escape(j.company)} <small>(fit {r['score']:.0f})</small><br>"
                   f"<small>{facts}</small><br>{escape(r['why'])}<br>"
                   f"<small>{cv}<code>jobapplier done {r['id']}</code></small></li>")
    page = (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f"<title>Jobs to finish by hand</title><style>{CSS}</style><h1>Jobs to finish by hand</h1>"
            f"<p>{len(items)} jobs, best fit first. After you apply, run the command under the job so it goes in "
            f"your tracker. If the job has closed, add <code>--closed</code>.</p><ol>{''.join(lis)}</ol></html>")
    path = app.cfg.home / "todo.html"
    path.write_text(page, "utf-8")
    return path, len(items)
