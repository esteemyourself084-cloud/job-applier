"""Email your CV to companies and recruiters that hire DevOps and IT support people.

Who gets an email:
  1. Job adverts already in jobs.db whose text invites you to email a CV ("email your CV
     to jane@agency.co.uk"). Only jobs that passed your settings (matched or later) and
     whose title fits your target roles are used.
  2. Anyone you list yourself in outreach.csv (columns: email, company, note), e.g.
     companies whose careers page says to send CVs to jobs@...

Rules it keeps:
  - Nothing is sent unless outreach.enabled = true in config.toml AND you run with --send.
    Without --send it only writes a preview of every email to out/outreach_preview.html.
  - Each address is emailed once, ever (the outreach table remembers), and at most
    outreach.daily_cap a day (default 20), with a 1-3 minute gap between emails, so
    Gmail doesn't flag you as spam.
  - Job-board, no-reply and personal webmail addresses are skipped.
  - Every email has your fixed CV attached (IT Support or DevOps version, picked from
    the job title) and ends with a line offering not to email again.

Sending uses Gmail with an app password, kept in environment variables you set yourself:
  GMAIL_ADDRESS       your Gmail address
  GMAIL_APP_PASSWORD  a 16-letter app password from myaccount.google.com/apppasswords
"""
from __future__ import annotations

import csv
import html
import os
import random
import re
import smtplib
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from . import fixedcv, render
from .matcher import target_role_hit
from .util import now, today

EMAIL_RX = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SKIP_DOMAINS = ("reed.co.uk", "adzuna", "indeed", "totaljobs", "cv-library", "linkedin", "monster",
                "jobsite", "glassdoor", "example.com", "gmail.com", "googlemail.com", "hotmail", "outlook.com",
                "yahoo", "icloud.com", "live.co.uk", "live.com", "jobvite", "greenhouse", "lever.co",
                "workable", "smartrecruiters", "ashbyhq", "sentry.io", "wixpress", "dwp.gov.uk")
SKIP_LOCAL = re.compile(r"^(no-?reply|do-?not-?reply|privacy|gdpr|dpo|data\.?protection|unsubscribe|abuse|"
                        r"postmaster|webmaster|support|accounts?|invoices?|billing|sales|marketing|press|media)@", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS outreach (
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT, company TEXT, job_id TEXT, subject TEXT,
  at TEXT, day TEXT, result TEXT
);
CREATE INDEX IF NOT EXISTS outreach_email ON outreach(email);
"""


@dataclass
class Target:
    email: str
    company: str
    title: str = ""           # the advertised job, if there is one
    job_id: str = ""
    source: str = ""          # "advert" or "your list"


@dataclass
class Email:
    target: Target
    subject: str
    body: str
    cv_path: Path
    version: str = ""
    extra: dict = field(default_factory=dict)


def usable(email: str) -> bool:
    e = email.lower().strip(".")
    return not SKIP_LOCAL.match(e) and not any(d in e.split("@", 1)[1] for d in SKIP_DOMAINS)


# An address in an advert is only for CVs when the text around it says so. Many adverts list
# an address just for disability adjustments - a CV sent there would be misused and unwelcome.
INVITES_CV = re.compile(r"\bcv\b|resume|apply|application|get in touch|interested|send|contact me|email me", re.I)
NOT_FOR_CVS = re.compile(r"adjustment|accommodation|disabilit|accessib|reasonable|additional support|"
                         r"privacy|data protection|gdpr|complain|fraud|scam|unsubscribe", re.I)


def emails_in(text: str) -> list[str]:
    seen, out = set(), []
    text = text or ""
    for m in EMAIL_RX.finditer(text):
        e = m.group(0).strip(".").lower()
        # the sentence(s) just before the address, without other addresses in it
        around = EMAIL_RX.sub(" ", text[max(0, m.start() - 160): m.start()] + " " + text[m.end(): m.end() + 30])
        around = re.split(r"(?<=[.!?])\s+(?=[A-Z])", around)
        around = " ".join(around[-2:])
        if e in seen or not usable(e) or NOT_FOR_CVS.search(around) or not INVITES_CV.search(around):
            continue
        seen.add(e)
        out.append(e)
    return out


class Outreach:
    def __init__(self, app):
        self.app, self.cfg, self.db = app, app.cfg, app.db
        self.db.con.executescript(SCHEMA)

    # who
    def already_emailed(self, email: str) -> bool:
        return self.db.con.execute("SELECT 1 FROM outreach WHERE email=? AND result='sent'",
                                   (email.lower(),)).fetchone() is not None

    def sent_today(self) -> int:
        return self.db.con.execute("SELECT COUNT(*) FROM outreach WHERE day=? AND result='sent'",
                                   (today(),)).fetchone()[0]

    def targets(self) -> list[Target]:
        roles = self.cfg.get("preferences.target_roles") or []
        found: dict[str, Target] = {}
        for row in self.db.list(["matched", "tailored", "approved", "applied", "prefilled", "needs_manual", "failed"]):
            if roles and not target_role_hit(row["title"] or "", roles):
                continue
            job = self.db.job(row)
            for e in emails_in(job.description):
                found.setdefault(e, Target(e, row["company"] or "", row["title"] or "", row["id"], "advert"))
        f = self.cfg.home / "outreach.csv"
        if f.exists():
            with f.open(newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    e = (r.get("email") or "").strip().lower()
                    if EMAIL_RX.fullmatch(e) and usable(e):
                        found.setdefault(e, Target(e, (r.get("company") or "").strip(), "", "", "your list"))
        return [t for t in found.values() if not self.already_emailed(t.email)]

    # what
    def compose(self, t: Target) -> Email:
        from .models import Job
        title = t.title or self.cfg.get("outreach.speculative_title", "Junior DevOps Engineer")
        job = Job(source="outreach", title=title, company=t.company, url="")
        built = fixedcv.build(job, self.app.profile, self.cfg)
        b = built.cv.get("basics", {})
        name = b.get("name", "")
        out = self.cfg.out_dir / "outreach"
        out.mkdir(parents=True, exist_ok=True)
        cv_path = out / f"{_slug(name)}_CV_{_slug(built.report.get('version') or 'CV')}.pdf"
        if not cv_path.exists() or cv_path.stat().st_mtime < self.cfg.cv_path.stat().st_mtime:
            render.cv_pdf(built.cv, cv_path)
        greeting = "Dear Hiring Manager,"
        if t.title:
            subject = f"Application: {t.title} - {name}"
            opening = (f"I saw your advert for the {t.title} role{' at ' + t.company if t.company else ''} "
                       f"and would like to apply. My CV is attached.")
        else:
            subject = f"{title} / IT Support - CV - {name}"
            opening = (f"I'm writing to ask whether {t.company or 'your company'} has any openings for a junior "
                       f"DevOps engineer or an IT support role, now or in the coming months. My CV is attached.")
        pitch = self.cfg.get("outreach.pitch") or (
            "I work hands-on with Linux, scripting and cloud tools, and I enjoy fixing problems for the people "
            "who use them. There's more detail in my CV.")
        body = (f"{greeting}\n\n{opening}\n\n{pitch}\n\n"
                f"I'd be glad to have a short call whenever suits you.\n\n"
                f"Kind regards,\n{name}\n{b.get('phone', '')}\n{b.get('email', '')}\n"
                + (f"{b.get('linkedin', '')}\n" if b.get("linkedin") else "")
                + "\nIf you'd rather not hear from me again, just reply and say so and I won't email again.")
        return Email(t, subject, body, cv_path, built.report.get("version", ""))

    # preview
    def preview(self, emails: list[Email]) -> Path:
        path = self.cfg.out_dir / "outreach_preview.html"
        cards = "".join(
            f"<div class=c><p class=m>To: <b>{html.escape(e.target.email)}</b> ({html.escape(e.target.company)}) · "
            f"{html.escape(e.target.source)} · CV: {html.escape(e.version)}</p>"
            f"<p class=s>{html.escape(e.subject)}</p><pre>{html.escape(e.body)}</pre></div>" for e in emails)
        path.write_text(
            "<!DOCTYPE html><meta charset=utf-8><title>Emails waiting to send</title><style>"
            "body{font-family:Segoe UI,Arial;max-width:820px;margin:30px auto;background:#f6f7f9}"
            ".c{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px 16px;margin:12px 0}"
            ".m{color:#555;font-size:13px}.s{font-weight:600}pre{white-space:pre-wrap;font-family:inherit}</style>"
            f"<h1>{len(emails)} email(s) waiting to send</h1>{cards or '<p>Nobody new to email.</p>'}",
            "utf-8")
        return path

    # send
    def run(self, send: bool = False, limit: int | None = None, smtp_factory=None, delay=None) -> dict:
        cap = int(self.cfg.get("outreach.daily_cap", 20))
        emails = [self.compose(t) for t in self.targets()]
        summary = {"waiting": len(emails), "sent": [], "failed": [], "preview": str(self.preview(emails))}
        if not send:
            return summary
        if not self.cfg.get("outreach.enabled", False):
            raise RuntimeError("outreach.enabled is false in config.toml - set it to true to send emails")
        user, pw = os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD")
        if not (user and pw):
            raise RuntimeError("set GMAIL_ADDRESS and GMAIL_APP_PASSWORD (a Gmail app password) first")
        room = max(0, cap - self.sent_today())
        if limit is not None:
            room = min(room, limit)
        smtp = (smtp_factory or (lambda: smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60)))()
        try:
            smtp.login(user, pw)
            for i, e in enumerate(emails[:room]):
                if i:
                    (delay or (lambda: time.sleep(random.uniform(60, 180))))()
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = user, e.target.email, e.subject
                msg.set_content(e.body)
                msg.add_attachment(e.cv_path.read_bytes(), maintype="application", subtype="pdf",
                                   filename=e.cv_path.name)
                try:
                    smtp.send_message(msg)
                    result = "sent"
                    summary["sent"].append(f"{e.target.email} ({e.target.company})")
                    self.app.echo(f"  ✉ sent to {e.target.email} ({e.target.company})")
                except Exception as ex:  # one bad address must not stop the rest
                    result = f"failed: {ex}"
                    summary["failed"].append(f"{e.target.email}: {ex}")
                self.db.con.execute(
                    "INSERT INTO outreach (email, company, job_id, subject, at, day, result) VALUES (?,?,?,?,?,?,?)",
                    (e.target.email, e.target.company, e.target.job_id, e.subject, now(), today(), result))
                self.db.con.commit()
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
        return summary


def _variants(cfg) -> list[dict]:
    try:
        return fixedcv.load(cfg)
    except Exception:
        return []


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")
