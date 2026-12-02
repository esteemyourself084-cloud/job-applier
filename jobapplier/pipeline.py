"""The steps the CLI strings together: discover -> match -> tailor -> review -> apply."""
from __future__ import annotations

import json
from pathlib import Path

from . import matcher, render, sources, tailor
from .applier import Applier, Result
from .config import Config
from .db import DB
from .models import Job
from .profile import Profile
from .sources import webpage
from .util import slugify, today


class App:
    def __init__(self, cfg: Config, llm=None, http=None, echo=print):
        self.cfg, self.echo = cfg, echo
        self.db = DB(cfg.db_path)
        self._llm, self._http, self._profile = llm, http, None

    @property
    def llm(self):
        if self._llm is None:
            from .llm import LLM
            self._llm = LLM(self.cfg.get("llm.model"), max_tokens=self.cfg.get("llm.max_tokens", 4096))
        return self._llm

    @property
    def http(self):
        if self._http is None:
            from .util import HTTP
            self._http = HTTP()
        return self._http

    @property
    def profile(self) -> Profile:
        if self._profile is None:
            self._profile = Profile.load(self.cfg.cv_path, self.cfg.answers_path)
        return self._profile

    # discover
    def fetch(self) -> int:
        jobs = sources.fetch_all(self.cfg, self.http, log=self.echo)
        added = sum(self.db.add_job(j) for j in jobs)
        self.echo(f"{added} new job(s) saved ({len(jobs) - added} duplicates ignored)")
        return added

    def add_url(self, url: str, browser: bool = True) -> Job | None:
        job = webpage.fetch(url, self.cfg, self.http, browser_fallback=browser)
        if self.db.add_job(job):
            self.echo(f"added [{job.id}] {job.title} @ {job.company}")
            return job
        self.echo(f"already saved: {job.title} @ {job.company}")
        return None

    def add_text(self, text: str, title: str, company: str, url: str = "", location: str = "") -> Job:
        job = Job(source="manual", title=title, company=company, url=url, apply_url=url,
                  location=location, description=text, external_id=url or f"{company}:{title}")
        self.db.add_job(job)
        self.echo(f"added [{job.id}] {title} @ {company}")
        return job

    # match
    def match(self, rescore: bool = False):
        rows = self.db.list(["new"] + (["skipped", "matched"] if rescore else []))
        for row in rows:
            job = sources.hydrate(self.db.job(row), self.cfg, self.http)
            self.db.update_job(job)
            try:
                m = matcher.score(job, self.profile, self.llm, self.cfg)
            except Exception as e:
                self.echo(f"  ! [{job.id}] {job.title}: {e}")
                continue
            status = matcher.decide(m, self.cfg)
            self.db.set(job.id, status=status, score=m["score"], match=m)
            mark = "✓" if status == "matched" else "·"
            self.echo(f"  {mark} {m['score']:5.0f}  [{job.id}] {job.title} @ {job.company} — {m.get('summary', '')[:90]}")

    # tailor
    def job_dir(self, job: Job) -> Path:
        d = self.cfg.out_dir / today() / f"{slugify(job.company, 25)}-{slugify(job.title, 35)}-{job.id[:6]}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def tailor(self, job_id: str) -> Path:
        row = self.db.get(job_id)
        job = self.db.job(row)
        t = tailor.tailor(job, self.profile, self.llm, self.cfg)
        d = Path(row["out_dir"]) if row["out_dir"] else self.job_dir(job)
        d.mkdir(parents=True, exist_ok=True)
        stem = render.file_stem(self.profile.name)
        render.cv_pdf(t.cv, d / f"{stem}_CV.pdf")
        render.cv_docx(t.cv, d / f"{stem}_CV.docx")
        if t.letter:
            render.letter_pdf(t.letter, t.cv["basics"], d / f"{stem}_Cover_Letter.pdf")
            (d / "cover_letter.txt").write_text(t.letter, "utf-8")
        (d / "tailored.json").write_text(tailor.dump(t), "utf-8")
        (d / "job.txt").write_text(job.as_prompt(100000), "utf-8")
        self.db.set(job.id, status="tailored", out_dir=str(d), tailoring=t.report)
        return d

    def files_for(self, row) -> tuple[dict, str]:
        d = Path(row["out_dir"])
        stem = render.file_stem(self.profile.name)
        files = {"cv_pdf": d / f"{stem}_CV.pdf", "cv_docx": d / f"{stem}_CV.docx",
                 "letter_pdf": d / f"{stem}_Cover_Letter.pdf"}
        files = {k: str(v) for k, v in files.items() if v.exists()}
        letter = (d / "cover_letter.txt").read_text("utf-8") if (d / "cover_letter.txt").exists() else ""
        return files, letter

    # apply
    def apply(self, job_id: str, submit: bool, ask=None, interactive=True) -> Result:
        row = self.db.get(job_id)
        if row["status"] not in ("approved", "prefilled", "needs_manual", "failed"):
            raise ValueError(f"[{row['id']}] is '{row['status']}' - approve it in `review` first")
        if self.db.submitted_today() >= int(self.cfg.get("apply.daily_cap", 10)):
            raise RuntimeError("daily application cap reached (apply.daily_cap)")
        job = self.db.job(row)
        files, letter = self.files_for(row)
        applier = Applier(self.cfg, self.llm, self.profile, ask=ask, interactive=interactive, echo=self.echo)
        try:
            res = applier.apply(job, files, letter, Path(row["out_dir"]), submit=submit)
        except Exception as e:
            res = Result(status="failed", notes=[str(e)])
        (Path(row["out_dir"]) / "apply_log.json").write_text(
            json.dumps({"status": res.status, "notes": res.notes, "fields": res.log}, indent=2), "utf-8")
        new_status = {"submitted": "applied", "submitted_by_user": "applied", "prefilled": "prefilled",
                      "unconfirmed": "needs_manual", "needs_manual": "needs_manual"}.get(res.status, "failed")
        self.db.set(job.id, status=new_status)
        self.db.log_application(job.id, "auto" if submit else "assist", res.status, "; ".join(res.notes), res.screenshot)
        return res
