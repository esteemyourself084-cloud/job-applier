"""Applying beyond Reed: closed adverts, sites left to you, sign-in walls and SmartRecruiters."""
import json

import pytest
from test_e2e import BOARD, H, OTHER_GETS, SUBMISSIONS, _apply, make_app, pytestmark as browser, server  # noqa: F401

from jobapplier import forms, sources, todo
from jobapplier.applier import Result
from jobapplier.models import Job
from jobapplier.pipeline import App

SEARCH = '<form action="/search"><input name="q" placeholder="What?"><button type="submit">Search</button></form>'
# SmartRecruiters style: every input and button sits inside a web component's shadow root.
SHADOW = """<html><body><h1>IT Support Analyst</h1><form id="f" action="/submit" method="post" enctype="multipart/form-data"></form>
<x-in label="First name" name="first_name" required></x-in><x-in label="Last name" name="last_name" required></x-in>
<x-in label="Email" name="email" type="email" required></x-in><x-in label="Resume" name="resume" type="file" required></x-in>
<x-btn>Submit</x-btn><script>
customElements.define('x-in', class extends HTMLElement { connectedCallback() {
  const r = this.attachShadow({mode: 'open'}), i = document.createElement('input');
  i.type = this.getAttribute('type') || 'text'; r.append(i); } });
customElements.define('x-btn', class extends HTMLElement { connectedCallback() {
  this.attachShadow({mode: 'open'}).innerHTML = '<button type="button"><slot></slot></button>';
  this.shadowRoot.querySelector('button').onclick = () => { const f = document.getElementById('f');
    for (const x of document.querySelectorAll('x-in')) { const i = x.shadowRoot.querySelector('input');
      i.name = x.getAttribute('name'); f.append(i); } f.submit(); }; } });
</script></body></html>"""


@browser
@pytest.mark.parametrize("text", ["Unfortunately, this job is no longer available", "This job has expired",
                                  "Job not found</p><p>The job you requested was not found."])
def test_closed_job_is_not_tried_again(server, workspace, text):  # noqa: F811
    H.extra = {"/closed": f"<html><body>{SEARCH}<p>{text}</p></body></html>"}
    res = _apply(server, workspace, "/closed/1")
    assert res.status == "closed" and SUBMISSIONS == [] and OTHER_GETS == []


@browser
def test_open_advert_is_not_called_closed(server, workspace):  # noqa: F811
    H.extra = {"/open": BOARD.replace("Provide first-line support.", "The position is open until filled.")}
    assert _apply(server, workspace, "/open/1").status == "submitted"


@browser
def test_hand_only_site_is_never_touched(server, workspace):  # noqa: F811
    workspace.set("apply.hand_only_hosts", ["127.0.0.1"])
    res = _apply(server, workspace, "/board/1")
    assert res.status == "by_hand" and SUBMISSIONS == [] and OTHER_GETS == [] and res.log == []


@browser
def test_human_check_is_left_for_you(server, workspace):  # noqa: F811
    H.extra = {"/check": "<html><body><h1>Let's confirm you are human</h1><button>Begin</button>"
                         "<select><option>English</option></select><button>Apply</button></body></html>"}
    res = _apply(server, workspace, "/check/1")
    assert res.status == "needs_manual" and any("human" in n for n in res.notes) and OTHER_GETS == []


@browser
def test_form_built_from_web_components(server, workspace):  # noqa: F811
    H.extra = {"/shadow": SHADOW}
    res = _apply(server, workspace, "/shadow/1")
    assert res.status == "submitted", (res.notes, res.log)
    s = SUBMISSIONS[-1]
    assert (s["first_name"], s["last_name"], s["email"]) == ("Sam", "Example", "sam@example.com")
    assert s["resume"]["size"] > 1000


def _autopilot(workspace, results):
    """Run autopilot over saved jobs with the browser step replaced by ready-made results."""
    for k in ("adzuna", "reed"):
        workspace.set(f"sources.{k}.enabled", False)
    app = App(workspace, llm=object(), echo=lambda *a: None)
    tried = []
    for n, (name, url) in enumerate(results):
        job = Job(source="adzuna", title=f"IT Support {name}", company=name, url=url, external_id=name)
        app.db.add_job(job)
        app.db.set(job.id, status="matched", score=90 - n)

    def apply(job_id, **kw):
        row = app.db.get(job_id)
        tried.append(row["company"])
        res = results[(row["company"], row["url"])]
        app.db.set(row["id"], status=res.status)
        app.db.log_application(row["id"], "auto", res.status, "; ".join(res.notes))
        return res
    app.apply, app.tailor = apply, lambda job_id: None
    summary = app.autopilot([], delay=lambda cfg: None)
    return app, tried, summary


def test_one_sign_in_page_does_not_stop_other_adzuna_jobs(workspace):
    adzuna = "https://www.adzuna.co.uk/jobs/details/"
    app, tried, summary = _autopilot(workspace, {
        ("A", adzuna + "1"): Result("needs_manual", login=True, host="www.reed.co.uk"),
        ("B", adzuna + "2"): Result("closed", host="www.adzuna.co.uk"),
        ("C", "https://www.reed.co.uk/jobs/3"): Result("needs_manual"),
        ("D", "https://uk.linkedin.com/jobs/4"): Result("needs_manual")})
    assert tried == ["A", "B"]  # C is on the site we're signed out of, D's site bans bots
    status = {r["company"]: r["status"] for r in app.db.list()}
    assert status == {"A": "approved", "B": "closed", "C": "matched", "D": "by_hand"}
    assert sum("signed you out" in x for x in summary["not_submitted"]) == 1


def test_unconfirmed_application_is_not_sent_twice(workspace):
    app = App(workspace, llm=object(), echo=lambda *a: None)
    job = Job(source="reed", title="IT Support", company="Co", url="https://www.reed.co.uk/jobs/1")
    app.db.add_job(job)
    app.db.set(job.id, status="needs_manual", score=90)
    app.db.log_application(job.id, "auto", "unconfirmed")
    _, tried, _ = _autopilot(workspace, {})
    assert tried == [] and app.db.attempts(job.id) == 1


def test_todo_page_and_done(workspace, monkeypatch):
    app = App(workspace, llm=object(), echo=lambda *a: None)

    def add(title, score, status, notes, url="https://example.com/1", company="Co"):
        job = Job(source="adzuna", title=title, company=company, url=url, external_id=title + url)
        app.db.add_job(job)
        app.db.set(job.id, status=status, score=score)
        app.db.log_application(job.id, "auto", status, notes)
        return job
    good = add("IT <b>Support</b>", 85, "by_hand", "www.totaljobs.com doesn't allow automated applications")
    add("Service Desk", 95, "needs_manual", "CAPTCHA on page", url="javascript:alert(1)")
    add("Weak fit", 30, "by_hand", "x")
    add("Gone", 90, "closed", "the job has closed")
    old = add("Old", 90, "by_hand", "x")
    app.db.set(old.id, created="2020-01-01T00:00:00+00:00")
    path, n = todo.write(app)
    page = path.read_text("utf-8")
    assert n == 2 and page.index("Service Desk") < page.index("IT &lt;b&gt;Support")
    assert "javascript:" not in page and "<b>Support" not in page
    assert "prove you" in page and "allow bots" in page

    sent = []
    monkeypatch.setattr(app, "notify_tracker", sent.append)
    app.done_by_hand(good.id[:8])
    app.done_by_hand(good.id[:8])
    assert len(sent) == 1 and app.db.get(good.id)["status"] == "applied"
    assert app.db.submitted_today() == 0  # your own applications don't use up the tool's daily cap
    assert app.already_applied(app.db.get(good.id)) and todo.write(app)[1] == 1


def test_smartrecruiters_country_pages_and_titles(workspace):
    calls = []

    class HTTP:
        def get(self, url, params=None, **kw):
            calls.append(params)
            n = params["offset"]
            title = "Retail Tech Support Analyst" if n else "Shop Assistant"
            rows = [{"id": str(n + i), "name": title, "location": {"city": "Nottingham", "country": "gb"}}
                    for i in range(100 if n == 0 else 1)]
            return type("R", (), {"json": lambda self: {"totalFound": 101, "content": rows}})()
    workspace.set("sources.smartrecruiters.boards", [{"name": "Entain", "country": "gb", "titles": ["tech support"]}])
    for k in ("adzuna", "reed"):
        workspace.set(f"sources.{k}.enabled", False)
    jobs = sources.fetch_all(workspace, HTTP(), log=lambda *a: None)
    assert [j.title for j in jobs] == ["Retail Tech Support Analyst"]
    assert [c["offset"] for c in calls] == [0, 100] and all(c["country"] == "gb" for c in calls)


def test_host_in():
    assert forms.host_in("www.totaljobs.com", ["totaljobs.com"]) and forms.host_in("indeed.com", ["indeed.com"])
    assert not forms.host_in("nottotaljobs.com", ["totaljobs.com"])
