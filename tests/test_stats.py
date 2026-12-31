import datetime as dt

from jobapplier.db import DB
from jobapplier.models import Job
from jobapplier.stats import normalise, render, summarise


def _apply(db, i, source, score, variant, days_ago):
    j = Job(source=source, external_id=str(i), title=f"Engineer {i}", company=f"Co{i}", url=f"u{i}",
            location=f"Town{i}")
    db.add_job(j)
    db.set(j.id, status="applied", score=score, variant=variant)
    db.log_application(j.id, "auto", "submitted")
    at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
    db.con.execute("UPDATE applications SET at=? WHERE job_id=?", (at, j.id))
    db.con.commit()
    return j.id


def test_stats_and_outcomes(tmp_path):
    db = DB(tmp_path / "j.db")
    ids = [_apply(db, i, "reed" if i < 6 else "adzuna", 75 if i % 2 else 62, "A" if i < 5 else "B", days)
           for i, days in enumerate([1, 3, 20, 20, 30, 2, 25, 25, 25, 40])]
    db.set_outcome(ids[0], normalise("reply"))
    db.set_outcome(ids[2], "interview")
    db.set_outcome(ids[3], "rejected")
    db.set_outcome(ids[6], "offer")
    s = summarise(db.applied_rows())
    t = s["totals"]
    assert (t["applied"], t["responses"], t["interviews"], t["offers"], t["rejected"]) == (10, 3, 2, 1, 1)
    assert t["response_rate"] == 30.0 and t["interview_rate"] == 20.0
    assert t["waiting"] == 2 and t["no_reply"] == 4          # 2 recent, 4 older than 14 days with no answer
    assert s["by"]["source"]["reed"]["applied"] == 6
    assert s["by"]["variant"]["A"]["responses"] == 2
    text = render(s)
    assert "Applications sent:  10" in text and "By CV version" in text and "By fit score" in text
    # a job not submitted doesn't count
    db.add_job(Job(source="reed", external_id="x", title="T", company="Z", url="ux", location="Y"))
    assert summarise(db.applied_rows())["totals"]["applied"] == 10


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    con = sqlite3.connect(tmp_path / "old.db")
    con.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, fp TEXT, source TEXT, title TEXT, company TEXT, url TEXT, "
                "status TEXT, score REAL, data TEXT, match TEXT, tailoring TEXT, out_dir TEXT, created TEXT, updated TEXT)")
    con.commit(); con.close()
    db = DB(tmp_path / "old.db")
    cols = {r[1] for r in db.con.execute("PRAGMA table_info(jobs)")}
    assert {"outcome", "outcome_at", "variant"} <= cols
