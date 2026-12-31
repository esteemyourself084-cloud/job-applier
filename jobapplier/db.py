"""SQLite store for jobs and application attempts."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import Job
from .util import now, today

# Job lifecycle:
# new -> matched | skipped -> tailored -> approved -> applied | prefilled | needs_manual | by_hand | closed | failed
STATUSES = ["new", "matched", "skipped", "tailored", "approved", "rejected",
            "applied", "prefilled", "needs_manual", "by_hand", "closed", "failed"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, fp TEXT, source TEXT, title TEXT, company TEXT, url TEXT,
  status TEXT DEFAULT 'new', score REAL, data TEXT, match TEXT, tailoring TEXT,
  out_dir TEXT, created TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS jobs_fp ON jobs(fp);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, at TEXT, day TEXT,
  mode TEXT, result TEXT, notes TEXT, screenshot TEXT
);
CREATE TABLE IF NOT EXISTS tracker_queue (  -- applications the job tracker hasn't received yet
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT UNIQUE, company TEXT, role TEXT
);
"""


class DB:
    def __init__(self, path: str | Path):
        self.con = sqlite3.connect(str(path))
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)

    def add_job(self, job: Job) -> bool:
        """Insert a job; returns False if it (or a cross-posted copy) already exists."""
        cur = self.con.execute("SELECT 1 FROM jobs WHERE id=? OR fp=?", (job.id, job.fp))
        if cur.fetchone():
            return False
        t = now()
        self.con.execute(
            "INSERT INTO jobs (id, fp, source, title, company, url, status, data, created, updated)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job.id, job.fp, job.source, job.title, job.company, job.url, "new",
             json.dumps(job.to_dict()), t, t))
        self.con.commit()
        return True

    def update_job(self, job: Job):
        self.con.execute("UPDATE jobs SET data=?, title=?, company=?, updated=? WHERE id=?",
                         (json.dumps(job.to_dict()), job.title, job.company, now(), job.id))
        self.con.commit()

    def get(self, job_id: str) -> sqlite3.Row | None:
        rows = self.con.execute("SELECT * FROM jobs WHERE id LIKE ?", (job_id + "%",)).fetchall()
        if len(rows) > 1:
            raise ValueError(f"ID prefix '{job_id}' is ambiguous")
        return rows[0] if rows else None

    def job(self, row) -> Job:
        return Job.from_dict(json.loads(row["data"]))

    def list(self, status: str | list[str] | None = None) -> list[sqlite3.Row]:
        if status is None:
            return self.con.execute("SELECT * FROM jobs ORDER BY created DESC").fetchall()
        sts = [status] if isinstance(status, str) else list(status)
        q = f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(sts))}) ORDER BY score DESC, created DESC"
        return self.con.execute(q, sts).fetchall()

    def set(self, job_id: str, **fields):
        for k in ("match", "tailoring"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        fields["updated"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
        self.con.commit()

    def log_application(self, job_id, mode, result, notes="", screenshot=""):
        self.con.execute(
            "INSERT INTO applications (job_id, at, day, mode, result, notes, screenshot) VALUES (?,?,?,?,?,?,?)",
            (job_id, now(), today(), mode, result, notes, screenshot))
        self.con.commit()

    def attempts(self, job_id: str) -> int:
        return self.con.execute("SELECT COUNT(*) FROM applications WHERE job_id=?", (job_id,)).fetchone()[0]

    def last_attempt(self, job_id: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 1",
                                (job_id,)).fetchone()

    def submitted_today(self) -> int:
        """Applications the tool sent today. Ones you sent yourself (`done`) don't use up the daily cap."""
        return self.con.execute(
            "SELECT COUNT(*) FROM applications WHERE day=? AND result IN ('submitted','submitted_by_user') AND mode != 'hand'",
            (today(),)).fetchone()[0]

    def counts(self) -> dict:
        return {r[0]: r[1] for r in self.con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")}
