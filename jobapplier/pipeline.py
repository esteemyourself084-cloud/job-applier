"""The steps the CLI strings together: discover -> match -> tailor -> review -> apply."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import forms, matcher, render, sources, tailor
from .applier import Applier, Result
from .config import Config
from .db import DB
from .models import Job
from .profile import Profile
from .sources import webpage
from .util import host, slugify, today


REED = "www.reed.co.uk"
FALSE_SUBMIT_FIXED = "2026-12-05"   # applications logged after this were checked for a real confirmation


class App:
    def __init__(self, cfg: Config, llm=None, http=None, echo=print):
        self.cfg, self.echo = cfg, echo
        self.db = DB(cfg.db_path)
        self._llm, self._http, self._profile = llm, http, None

    @property
    def llm(self):
        if self._llm is None:
            from .llm import make_llm
            self._llm = make_llm(self.cfg)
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
    def match(self, rescore: bool = False, on_match=None):
        """Score jobs. Jobs whose title matches one of your target roles go first, newest
        first, so the likeliest applications don't wait behind hundreds of others.
        on_match(job_id, match) is called straight after each job that passes."""
        rows = self.db.list(["new"] + (["skipped", "matched"] if rescore else []))
        targets = self.cfg.get("preferences.target_roles") or []
        rows = sorted(rows, key=lambda r: r["created"] or "", reverse=True)
        rows = sorted(rows, key=lambda r: 0 if matcher.target_role_hit(r["title"] or "", targets) else 1)
        for row in rows:
            job = sources.hydrate(self.db.job(row), self.cfg, self.http)
            self.db.update_job(job)
            from . import locations
            if matcher.training_scheme(job.title):
                why = "a paid training scheme, not a job"
                self.db.set(job.id, status="skipped", score=0, match={"score": 0, "summary": why, "deal_breakers": [why]})
                self.echo(f"  ·     -  [{job.id}] {job.title} @ {job.company} — {why}")
                continue
            ok, why = locations.check(job, self.cfg)
            if not ok:
                self.db.set(job.id, status="skipped", score=0, match={"score": 0, "summary": why, "deal_breakers": [why]})
                self.echo(f"  ·     -  [{job.id}] {job.title} @ {job.company} — {why}")
                continue
            try:
                m = matcher.score(job, self.profile, self.llm, self.cfg, pay_note=why)
            except Exception as e:
                self.echo(f"  ! [{job.id}] {job.title}: {e}")
                continue
            status = matcher.decide(m, self.cfg)
            self.db.set(job.id, status=status, score=m["score"], match=m)
            mark = "✓" if status == "matched" else "·"
            self.echo(f"  {mark} {m['score']:5.0f}  [{job.id}] {job.title} @ {job.company} — {m.get('summary', '')[:90]}")
            if status == "matched" and on_match:
                on_match(job.id, m)

    def repair_false_submissions(self) -> int:
        """Before 4 Dec 2026 the tool could fill a job board's "email me similar jobs" box,
        click it and log the job as applied. An application always attaches your CV or
        fills in your name, so any "submitted" log with neither was not an application:
        put those jobs back in the queue. Safe to run every time."""
        from .forms import NAME_RX
        fixed = 0
        # Undo an earlier mistake in this repair: one-click "apply with your profile" sends
        # (Reed) fill no name and upload no CV, yet are real. Only logs from before the
        # job-board bug was fixed (5 Dec 2026) can be false, so anything later is put back.
        for app_id, job_id in self.db.con.execute(
                "SELECT id, job_id FROM applications WHERE result = 'not_sent' AND at >= ?", (FALSE_SUBMIT_FIXED,)).fetchall():
            self.db.con.execute("UPDATE applications SET result='submitted', notes='' WHERE id=?", (app_id,))
            self.db.set(job_id, status="applied")
        rows = self.db.con.execute(
            "SELECT a.id, a.job_id, j.out_dir FROM applications a JOIN jobs j ON j.id = a.job_id "
            "WHERE a.result = 'submitted' AND a.at < ?", (FALSE_SUBMIT_FIXED,)).fetchall()
        for app_id, job_id, out_dir in rows:
            log = Path(out_dir or "") / "apply_log.json"
            try:
                fields = json.loads(log.read_text("utf-8")).get("fields", [])
            except Exception:
                continue
            real = any((f.get("action") == "upload" and str(f.get("result", "")).startswith("uploaded")) or
                       (f.get("action") == "fill" and NAME_RX.search(f.get("field") or "")) for f in fields)
            if not real:
                self.db.con.execute("UPDATE applications SET result='not_sent', notes=? WHERE id=?",
                                    ("filled a job-board alert form, not an application", app_id))
                self.db.set(job_id, status="approved")
                fixed += 1
        self.db.con.commit()
        if fixed:
            self.echo(f"{fixed} job(s) wrongly logged as applied were put back in the queue")
        return fixed

    def already_applied(self, row) -> bool:
        """This job, or the same job posted on another site (same company and title),
        already has an application that went through."""
        from .util import norm_words
        key = (norm_words(row["company"] or ""), norm_words(row["title"] or ""))
        for jid, company, title in self.db.con.execute(
                "SELECT j.id, j.company, j.title FROM applications a JOIN jobs j ON j.id = a.job_id "
                "WHERE a.result IN ('submitted','submitted_by_user')"):
            if jid == row["id"] or (norm_words(company or ""), norm_words(title or "")) == key:
                return True
        return False

    def attempted_elsewhere(self, row) -> bool:
        """Another copy of this advert (same company and title, e.g. one per town) has
        already been tried, whatever the result. Its own retry covers it."""
        from .util import norm_words
        key = (norm_words(row["company"] or ""), norm_words(row["title"] or ""))
        for jid, company, title in self.db.con.execute(
                "SELECT DISTINCT j.id, j.company, j.title FROM applications a JOIN jobs j ON j.id = a.job_id "
                "WHERE j.id != ? AND j.status != 'closed'", (row["id"],)):
            if (norm_words(company or ""), norm_words(title or "")) == key:
                return True
        return False

    def redecide(self) -> int:
        """Re-apply the current score threshold and deal-breaker rules to jobs that were
        already scored and skipped - no AI calls, so it's instant. Returns how many now match."""
        from . import locations
        n = back = 0
        for row in self.db.list("skipped"):
            if not row["score"]:
                # skipped by the location/pay check: score it if your rules now allow it
                try:
                    if locations.check(self.db.job(row), self.cfg)[0]:
                        self.db.set(row["id"], status="new")
                        back += 1
                except Exception:
                    pass
                continue
            if not row["match"]:
                continue
            try:
                m = json.loads(row["match"])
            except ValueError:
                continue
            m["score"] = float(row["score"])
            if matcher.decide(m, self.cfg) == "matched":
                self.db.set(row["id"], status="matched")
                n += 1
        if n or back:
            self.echo(f"{n} previously skipped job(s) now pass your settings; {back} more will be scored again")
        return n

    # tailor
    def job_dir(self, job: Job) -> Path:
        d = self.cfg.out_dir / today() / f"{slugify(job.company, 25)}-{slugify(job.title, 35)}-{job.id[:6]}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def tailor(self, job_id: str) -> Path:
        row = self.db.get(job_id)
        job = self.db.job(row)
        if self.cfg.get("cv.mode", "tailored") == "fixed":
            from . import fixedcv
            t = fixedcv.build(job, self.profile, self.cfg)
        else:
            t = tailor.tailor(job, self.profile, self.llm, self.cfg)
        d = Path(row["out_dir"]) if row["out_dir"] else self.job_dir(job)
        d.mkdir(parents=True, exist_ok=True)
        stem = render.file_stem(self.profile.name)
        ready = self.ready_made_cv()
        if ready:  # your own finished CV, sent exactly as it is
            shutil.copyfile(ready["pdf"], d / f"{stem}_CV.pdf")
            (d / f"{stem}_CV.docx").unlink(missing_ok=True)
            if ready.get("docx"):
                shutil.copyfile(ready["docx"], d / f"{stem}_CV.docx")
        else:
            render.cv_pdf(t.cv, d / f"{stem}_CV.pdf")
            render.cv_docx(t.cv, d / f"{stem}_CV.docx")
        if t.letter:
            render.letter_pdf(t.letter, t.cv["basics"], d / f"{stem}_Cover_Letter.pdf")
            (d / "cover_letter.txt").write_text(t.letter, "utf-8")
        (d / "tailored.json").write_text(tailor.dump(t), "utf-8")
        (d / "job.txt").write_text(job.as_prompt(100000), "utf-8")
        self.db.set(job.id, status="tailored", out_dir=str(d), tailoring=t.report)
        return d

    def ready_made_cv(self) -> dict | None:
        """[cv] file = "My_CV.pdf" (and file_docx = "My_CV.docx"): attach this finished
        CV to every application instead of building one. Paths are relative to your
        job-search folder unless they are absolute."""
        out = {}
        for key, name in (("pdf", "cv.file"), ("docx", "cv.file_docx")):
            v = self.cfg.get(name)
            if v:
                f = Path(v).expanduser()
                f = f if f.is_absolute() else self.cfg.home / f
                if f.exists():
                    out[key] = f
        return out if "pdf" in out else None

    def files_for(self, row) -> tuple[dict, str]:
        d = Path(row["out_dir"])
        stem = render.file_stem(self.profile.name)
        files = {"cv_pdf": d / f"{stem}_CV.pdf", "cv_docx": d / f"{stem}_CV.docx",
                 "letter_pdf": d / f"{stem}_Cover_Letter.pdf"}
        files = {k: str(v) for k, v in files.items() if v.exists()}
        letter = (d / "cover_letter.txt").read_text("utf-8") if (d / "cover_letter.txt").exists() else ""
        return files, letter

    # autopilot: everything, no human in the loop
    def autopilot(self, urls: list[str] | None = None, delay=None) -> dict:
        """fetch -> match -> tailor -> submit, one job at a time: each good match is
        applied to as soon as it is scored, instead of waiting until every job has been
        scored (which with a local model can take all day). Returns a summary."""
        from .applier import polite_delay
        summary = {"added": 0, "matched": 0, "tailored": 0, "submitted": [], "not_submitted": [], "errors": []}
        try:
            summary["added"] += self.fetch()
        except Exception as e:
            summary["errors"].append(f"fetch: {e}")
        for u in urls or []:
            try:
                summary["added"] += bool(self.add_url(u, browser=False))
            except Exception as e:
                summary["errors"].append(f"{u}: {e}")
        threshold = float(self.cfg.get("apply.auto_approve_min_score") or self.cfg.get("matching.min_score", 65))
        cap = int(self.cfg.get("apply.daily_cap", 10))

        login_walls: set[str] = set()   # sites that asked you to sign in during this run

        def hand_only(site: str) -> bool:
            return forms.host_in(site, self.cfg.get("apply.hand_only_hosts"))

        def go(job_id: str):
            row = self.db.get(job_id)
            line = f"[{row['id'][:8]}] {row['title']} @ {row['company']}"
            if self.db.submitted_today() >= cap:
                return  # stays matched/tailored; the next run picks it up
            if self.already_applied(row):
                self.db.set(job_id, status="applied")  # never apply to the same job twice
                return
            if matcher.training_scheme(row["title"]):
                self.db.set(job_id, status="skipped")
                return
            if self.attempted_elsewhere(row):
                return  # the same advert posted for another town was already tried
            site = host(row["url"] or "")
            if hand_only(site):
                self.db.set(job_id, status="by_hand")
                return
            if site in login_walls:
                return  # don't spend time writing CVs for a site you're signed out of; next run retries
            files_ready = bool(row["out_dir"]) and any(Path(row["out_dir"]).glob("*_CV.pdf"))
            if files_ready:
                # a CV written before you last edited cv.master.json is out of date: write it again
                cv_pdf = next(Path(row["out_dir"]).glob("*_CV.pdf"))
                sources = [self.cfg.cv_path]
                if self.cfg.get("cv.mode", "tailored") == "fixed":  # cheap to rebuild, so any settings change counts
                    sources += [self.cfg.home / "cv.variants.json", self.cfg.home / "config.toml"]
                ready = self.ready_made_cv()
                if ready:
                    sources += list(ready.values())
                for src in sources:
                    if src.exists() and src.stat().st_mtime > cv_pdf.stat().st_mtime:
                        files_ready = False
            if row["status"] in ("matched", "tailored") or not files_ready:
                try:
                    self.tailor(job_id)
                    summary["tailored"] += 1
                except Exception as e:
                    summary["errors"].append(f"tailor {job_id[:8]}: {e}")
                    return
            self.db.set(job_id, status="approved")
            try:
                res = self.apply(job_id, submit=True, interactive=False)
            except Exception as e:
                summary["not_submitted"].append(f"{line}: {e}")
                return
            if res.login and res.host:
                # The site that asked, not the one that linked to it: one Adzuna link that ends
                # on a sign-in page must not stop every other Adzuna job.
                if res.host not in login_walls:
                    summary["not_submitted"].append(
                        f"{res.host} signed you out - run `jobapplier login https://{res.host}` "
                        f"and tick 'keep me signed in'")
                login_walls.add(res.host)
                if res.host == REED:
                    self.db.set(job_id, status="approved")  # you have an account there: try again next run
            if res.status == "submitted":
                summary["submitted"].append(line)
                self.echo(f"  ✓ SUBMITTED {line}")
                (delay or polite_delay)(self.cfg)
            else:
                summary["not_submitted"].append(f"{line}: {res.status} — {'; '.join(res.notes)}")

        # 1. jobs already scored, tailored or approved in earlier runs (including ones that
        #    pass now because the threshold or deal-breaker rules changed)
        self.sync_tracker()   # applications sent while the job tracker was off
        self.repair_false_submissions()
        self.redecide()
        for row in self.db.list(["approved", "tailored", "matched"]):
            if (row["score"] or 0) >= threshold:
                go(row["id"])
        # 2. earlier attempts that didn't go through get one more try (the tool may have been fixed)
        for row in self.db.list(["prefilled", "needs_manual", "failed"]):
            if matcher.training_scheme(row["title"]):
                self.db.set(row["id"], status="skipped")
            elif (self.db.last_attempt(row["id"]) or {"result": ""})["result"] == "unconfirmed":
                pass  # it may have gone through: applying again could send it twice
            elif self.db.attempts(row["id"]) < 2:
                go(row["id"])

        # 3. score new jobs, applying to each good match straight away
        def on_match(job_id, m):
            summary["matched"] += 1
            if m["score"] >= threshold:
                go(job_id)
        self.match(on_match=on_match)
        if self.db.submitted_today() >= cap:
            summary["not_submitted"].append(f"daily cap of {cap} reached - remaining matches wait for the next run")
        # 4. email your CV to adverts that ask for CVs by email, and to outreach.csv (if turned on)
        if self.cfg.get("outreach.enabled", False) and self.cfg.get("outreach.with_autopilot", True):
            from .outreach import Outreach
            try:
                o = Outreach(self).run(send=True)
                summary["emailed"] = o["sent"]
                summary["errors"] += [f"email {x}" for x in o["failed"]]
            except Exception as e:
                summary["errors"].append(f"outreach: {e}")
        report = self.cfg.out_dir / today() / "autopilot_report.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        with report.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## Run {__import__('datetime').datetime.now():%H:%M}\n\n")
            fh.write(f"New jobs: {summary['added']} · matched: {summary['matched']} · tailored: {summary['tailored']}\n\n")
            fh.write("### Submitted\n" + "".join(f"- {s}\n" for s in summary["submitted"] or ["none"]) + "\n")
            fh.write("### Not submitted (finish by hand)\n" + "".join(f"- {s}\n" for s in summary["not_submitted"] or ["none"]) + "\n")
            if summary.get("emailed"):
                fh.write("### CV emailed to\n" + "".join(f"- {s}\n" for s in summary["emailed"]) + "\n")
            if summary["errors"]:
                fh.write("### Errors\n" + "".join(f"- {s}\n" for s in summary["errors"]) + "\n")
        summary["report"] = str(report)
        return summary

    # apply
    def apply(self, job_id: str, submit: bool, ask=None, interactive=True) -> Result:
        row = self.db.get(job_id)
        if row["status"] not in ("approved", "prefilled", "needs_manual", "failed"):
            raise ValueError(f"[{row['id']}] is '{row['status']}' - approve it in `review` first")
        if self.db.submitted_today() >= int(self.cfg.get("apply.daily_cap", 10)):
            raise RuntimeError("daily application cap reached (apply.daily_cap)")
        job = self.db.job(row)
        files, letter = self.files_for(row)
        applier = Applier(self.cfg, self.llm, self.profile.for_job(job), ask=ask, interactive=interactive, echo=self.echo)
        try:
            res = applier.apply(job, files, letter, Path(row["out_dir"]), submit=submit)
        except Exception as e:
            res = Result(status="failed", notes=[str(e)])
        (Path(row["out_dir"]) / "apply_log.json").write_text(
            json.dumps({"status": res.status, "notes": res.notes, "fields": res.log}, indent=2), "utf-8")
        new_status = {"submitted": "applied", "submitted_by_user": "applied", "prefilled": "prefilled",
                      "unconfirmed": "needs_manual", "needs_manual": "needs_manual", "by_hand": "by_hand", "closed": "closed"}.get(res.status, "failed")
        self.db.set(job.id, status=new_status)
        self.db.log_application(job.id, "auto" if submit else "assist", res.status, "; ".join(res.notes + ([f"stopped at {res.host}"] if res.host and new_status != "applied" else [])), res.screenshot)
        if new_status == "applied":
            self.notify_tracker(job)
        return res

    def done_by_hand(self, job_id: str) -> Job:
        """You applied yourself: record it, so the tool never applies again, and tell the tracker."""
        row = self.db.get(job_id)
        if not row:
            raise ValueError(f"no job with id {job_id}")
        job = self.db.job(row)
        if row["status"] == "applied":
            return job
        self.db.set(job.id, status="applied")
        self.db.log_application(job.id, "hand", "submitted_by_user")
        self.notify_tracker(job)
        return job

    def notify_tracker(self, job: Job) -> None:
        """Queue this application for the job tracker, then send whatever is waiting."""
        if not self.cfg.get("tracker.url"):
            return
        self.db.con.execute("INSERT OR IGNORE INTO tracker_queue (job_id, company, role) VALUES (?,?,?)",
                            (job.id, job.company, job.title))
        self.db.con.commit()
        self.sync_tracker()

    def sync_tracker(self) -> int:
        """Send waiting applications to the job tracker, oldest first. They stay queued
        until it accepts them, so nothing is lost while it's off. Returns how many still wait."""
        url = self.cfg.get("tracker.url")
        rows = self.db.con.execute("SELECT * FROM tracker_queue ORDER BY id").fetchall()
        if not url or not rows:
            return len(rows)
        import requests
        for n, r in enumerate(rows):
            try:
                requests.post(url, data={"company": r["company"], "role": r["role"]}, timeout=5).raise_for_status()
            except requests.RequestException as e:
                left = len(rows) - n
                self.echo(f"Could not update the job tracker: {e}\n{left} application(s) saved to send when it's back on")
                return left
            self.db.con.execute("DELETE FROM tracker_queue WHERE id=?", (r["id"],))
            self.db.con.commit()
            self.echo(f"Added to job tracker: {r['role']} @ {r['company']}")
        return 0
