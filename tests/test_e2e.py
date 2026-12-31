"""End-to-end: local job page + application form, real Chrome (headless), fake Claude."""
import json
from email.parser import BytesParser
from email.policy import default
import os
import re
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobapplier.llm import FakeLLM
from jobapplier.pipeline import App

pytestmark = pytest.mark.skipif(not (shutil.which("google-chrome") or os.environ.get("JA_E2E")),
                                reason="needs a browser")

JOB_PAGE = """<html><head><title>DevOps Engineer</title><script type="application/ld+json">
{"@type":"JobPosting","title":"DevOps Engineer","hiringOrganization":{"name":"Widgets Ltd"},
 "jobLocation":{"address":{"addressLocality":"Cambridge"}},
 "description":"<p>Join our platform team. You will automate Linux infrastructure, write Terraform for AWS, build CI pipelines with GitHub Actions and help run Docker workloads. We value Bash and Python scripting, monitoring experience, and a calm approach to on-call. Nice to have: Kubernetes. Hybrid working from our Cambridge office two days a week, with flexible hours, learning budget and a friendly team that ships small changes often and reviews each other's code.</p>"}
</script></head><body><h1>DevOps Engineer</h1><a href="/apply">Apply now</a></body></html>"""

FORM = """<html><body><h1>Apply: DevOps Engineer</h1>
<form action="/submit" method="post" enctype="multipart/form-data">
 <label for="fn">First name *</label><input id="fn" name="first_name" required>
 <label for="ln">Last name *</label><input id="ln" name="last_name" required>
 <label>Email address <input type="email" name="email" required></label>
 <label for="ph">Phone</label><input id="ph" name="phone" type="tel">
 <label for="li">LinkedIn URL</label><input id="li" name="linkedin">
 <label for="cv">Resume/CV *</label><input id="cv" type="file" name="resume" required>
 <label for="cl">Cover letter</label><input id="cl" type="file" name="cover">
 <label for="rtw">Do you have the right to work in the UK?</label>
 <select id="rtw" name="rtw"><option value="">Select...</option><option>Yes</option><option>No</option></select>
 <fieldset><legend>Will you require visa sponsorship?</legend>
  <label><input type="radio" name="sponsor" value="y"> Yes</label>
  <label><input type="radio" name="sponsor" value="n"> No</label></fieldset>
 <label for="g">Gender</label>
 <select id="g" name="gender"><option value=""></option><option>Male</option><option>Female</option><option>Prefer not to say</option></select>
 <label for="why">Why do you want to work at Widgets?</label><textarea id="why" name="why"></textarea>
 <label><input type="checkbox" name="news"> Send me marketing emails</label>
 <label><input type="checkbox" name="privacy" required> I agree to the privacy policy</label>
 <button type="submit">Submit application</button>
</form></body></html>"""

# A Jobvite-style flow: a data-consent page whose dropdown is re-rendered by the page's
# framework after load, then a form whose CV upload sits behind a "Select" menu.
JV_JOB = JOB_PAGE.replace('href="/apply"', 'href="/jv/apply"')
JV_APPLY = """<html><body><h1>Data Consent</h1><div id="root">
<form id="consent"><label for="c">Location of Residence and Language:</label>
<select id="c" required><option value="">Select your location of residence and language</option>
<option value="g1">Global - English</option></select>
<div id="pol" style="display:none"><p>Use of your information...</p>
<button type="submit">I Accept</button> <a href="/jv/job">I Decline</a></div></form></div>
<script>
const wire = () => document.getElementById('c').addEventListener('change', e => {
  document.getElementById('pol').style.display = e.target.value ? 'block' : 'none'; });
// re-render the dropdown after load, as Angular does (drops any attributes added to it)
setTimeout(() => { const o = document.getElementById('c'); o.replaceWith(o.cloneNode(true)); wire(); }, 400);
wire();
document.getElementById('consent').addEventListener('submit', e => { e.preventDefault();
  if (!document.getElementById('c').value) return;
  document.getElementById('root').innerHTML = `
  <form action="/submit" method="post" enctype="multipart/form-data" id="app">
   <h2>Add Resume*</h2><button type="button" id="sel">Select</button>
   <ul id="menu" style="display:none"><li><a href="#" id="up">Upload from Computer</a></li></ul>
   <label for="fn">First Name*</label><input id="fn" name="first_name" required>
   <label for="ln">Last Name*</label><input id="ln" name="last_name" required>
   <label for="em">Email*</label><input id="em" name="email" type="email" required>
   <button type="submit">Send Application</button></form>`;
  document.getElementById('sel').onclick = () => document.getElementById('menu').style.display = 'block';
  document.getElementById('up').onclick = ev => { ev.preventDefault();
    const f = document.createElement('input'); f.type = 'file'; f.name = 'resume'; f.style.display = 'none';
    document.getElementById('app').appendChild(f); f.click(); };
});
</script></body></html>"""

# A job-board advert (Adzuna/Reed style): a search box, an "email me similar jobs" form
# and an "Apply for this job" link. Only the real application may be filled and sent.
BOARD = """<html><body><form action="/search"><input placeholder="What?" name="q"><input placeholder="Where?" name="w">
<button type="submit">Search</button></form>
<h1>IT Support</h1><p>Provide first-line support.</p>
<form action="/alert"><label>Receive similar jobs by email <input type="email" name="email"></label>
<button type="submit">Create alert</button></form>
<div class="modal"><p>Leave us your email address and we'll send you similar new jobs</p>
<form action="/alert"><input type="email" name="email2" aria-label="Leave us your email address">
<button type="submit">Create email alert</button><a href="#">No, thanks</a></form></div>
<a href="/apply">Apply for this job</a></body></html>"""
OTHER_GETS = []

# Reed-style "apply with your profile": logged-in one-click window with your saved details,
# an invisible reCAPTCHA in the page, and a 'Submit application' button.
REED = """<html><body><form action="/search"><input placeholder="e.g. business analyst" name="q">
<input placeholder="town or postcode" name="w"><button type="submit">Search jobs</button></form>
<iframe src="/recaptcha/api2/anchor?size=invisible" style="width:256px;height:60px;position:fixed;left:-9999px"></iframe>
<div id="onetrust-banner-sdk"><p>We use cookies.</p><button>Accept</button><button>Reject</button></div>
<h1>IT Support Analyst</h1><p>First-line support at Co.</p><button id="ap">Apply now</button>
<div id="modal" role="dialog" style="display:none"><h2>Application</h2><p>IT Support Analyst</p><p>About you</p>
<p>Sam Example</p><p>sam@example.com</p><p>Sam_CV.docx</p>
<form action="/submit" method="post" enctype="multipart/form-data"><input type="hidden" name="quick" value="1">
<button type="submit">Submit application</button></form></div>
<script>document.getElementById('ap').onclick = () => document.getElementById('modal').style.display = 'block';</script>
</body></html>"""
# Adzuna-style: a pop-up covering the page, so clicking "Apply for this job" times out.
COVERED = BOARD.replace('<div class="modal">',
    '<div class="modal" style="position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:9">')
BLOCKED = "<html><body><h1>Our systems have detected suspicious behaviour associated with this request.</h1></body></html>"

SUBMISSIONS = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path.startswith("/recaptcha"):
            return self._send("<html><body><div class='rc-anchor'></div></body></html>")
        if self.path.startswith("/setcookie"):
            self.send_response(200)
            self.send_header("Set-Cookie", "session=abc123; Path=/")   # a session cookie: no expiry
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<p>signed in</p>")
            return
        if self.path.startswith("/reed"):
            return self._send(REED)
        if self.path.startswith("/covered"):
            return self._send(COVERED)
        if self.path.startswith("/blocked"):
            return self._send(BLOCKED)
        if self.path.startswith(("/alert", "/search")):
            OTHER_GETS.append(self.path)
            return self._send("<p>Alert created. No, thanks. Thank you!</p>")
        for prefix, body in getattr(H, "extra", {}).items():
            if self.path.startswith(prefix):
                return self._send(body)
        if self.path.startswith("/board"):
            return self._send(BOARD)
        if self.path.startswith("/jv/job"):
            return self._send(JV_JOB)
        if self.path.startswith("/jv/apply"):
            return self._send(JV_APPLY)
        self._send(JOB_PAGE if self.path.startswith("/job") else FORM)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        msg = BytesParser(policy=default).parsebytes(
            f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body)
        data = {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            payload = part.get_payload(decode=True) or b""
            fn = part.get_filename()
            if fn is not None:
                if fn:
                    data[name] = {"filename": fn, "size": len(payload)}
            else:
                data[name] = payload.decode()
        SUBMISSIONS.append(data)
        self._send("<h1>Thank you! Your application has been received.</h1>")


@pytest.fixture
def server():
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def fake_claude(system, user):
    if "recruiter" in system:
        return {"score": 82, "seniority_fit": "good", "must_haves_met": ["AWS", "Terraform"],
                "must_haves_missing": ["Kubernetes"], "deal_breakers": [], "summary": "Strong junior fit"}
    if "tailor CVs" in system:
        return {"headline": "DevOps Engineer",
                "summary": "DevOps engineer automating Linux infrastructure with Bash, Python and Terraform on AWS.",
                "experience": [{"id": "exp1", "bullets": [
                    {"text": "Built a GitHub Actions pipeline to test and deploy internal tools", "source": 2},
                    {"text": "Ran Kubernetes for 300 services", "source": 1}]}],
                "projects": [], "skills": {"Cloud": ["AWS", "Terraform", "Kubernetes"]},
                "keywords_covered": ["AWS"], "gaps": ["Kubernetes"],
                "cover_letter": "Dear Hiring Manager,\n\nI automate Linux infrastructure with Terraform on AWS "
                                "and would love to do it at Widgets Ltd.\n\nSam Example"}
    if "application form" in system:
        fields = json.loads(re.search(r"FIELDS \(JSON\): (.*?)\n\nReturn JSON", user, re.S).group(1))
        out = {}
        for f in fields:
            if "Why" in f["label"]:
                out[f["id"]] = {"action": "fill", "value": "I enjoy automating Linux infrastructure.", "generated": True}
            else:
                out[f["id"]] = {"action": "skip"}
        return out
    raise AssertionError(system[:80])


def make_app(workspace, allow_generated):
    workspace.set("browser.headless", True)
    workspace.set("browser.no_sandbox", True)
    workspace.set("apply.auto_submit_hosts", ["127.0.0.1"])
    workspace.set("apply.allow_generated_answers_in_auto", allow_generated)
    return App(workspace, llm=FakeLLM(fake_claude), echo=lambda *a: None)


def test_full_pipeline_submits(server, workspace):
    SUBMISSIONS.clear()
    app = make_app(workspace, allow_generated=True)
    job = app.add_url(server + "/job/1", browser=False)
    assert job.company == "Widgets Ltd"
    app.db.set(job.id, **{})  # no-op
    job.apply_url = server + "/job/1"   # start from the job page: tool must click "Apply now"
    app.db.update_job(job)
    app.match()
    assert app.db.get(job.id)["status"] == "matched"
    d = app.tailor(job.id)
    rep = json.loads(app.db.get(job.id)["tailoring"])
    assert "Kubernetes" in rep["dropped_skills"] and rep["replaced_bullets"]
    assert (d / "Sam_Example_CV.pdf").exists() and (d / "Sam_Example_Cover_Letter.pdf").exists()
    app.db.set(job.id, status="approved")
    res = app.apply(job.id, submit=True, interactive=False)
    assert res.status == "submitted", (res.notes, res.log)
    s = SUBMISSIONS[-1]
    assert s["first_name"] == "Sam" and s["last_name"] == "Example" and s["email"] == "sam@example.com"
    assert s["linkedin"] == "https://linkedin.com/in/sam"
    assert s["resume"]["filename"] == "Sam_Example_CV.pdf" and s["resume"]["size"] > 1000
    assert s["cover"]["filename"] == "Sam_Example_Cover_Letter.pdf"
    assert s["rtw"] == "Yes" and s["sponsor"] == "n" and s["gender"] == "Prefer not to say"
    assert s["privacy"] == "on" and "news" not in s
    assert s["why"].startswith("I enjoy")
    assert app.db.get(job.id)["status"] == "applied"
    assert app.db.submitted_today() == 1


def test_ai_answers_block_auto_submit(server, workspace):
    SUBMISSIONS.clear()
    app = make_app(workspace, allow_generated=False)
    job = app.add_text("Automate Linux with Terraform on AWS. " * 30, "DevOps Engineer", "Widgets Ltd",
                       url=server + "/apply")
    app.db.set(job.id, status="matched")
    app.tailor(job.id)
    app.db.set(job.id, status="approved")
    res = app.apply(job.id, submit=True, interactive=False)
    assert res.status == "prefilled"
    assert any("AI-written" in n for n in res.notes)
    assert SUBMISSIONS == []


def test_autopilot_applies_without_review(server, workspace):
    SUBMISSIONS.clear()
    app = make_app(workspace, allow_generated=True)
    app.cfg.set("apply.mode", "auto")
    app.cfg.set("apply.auto_submit_hosts", ["*"])
    app.cfg.set("sources.adzuna.enabled", False)
    app.cfg.set("sources.reed.enabled", False)
    s = app.autopilot([server + "/job/2"], delay=lambda cfg: None)
    assert len(s["submitted"]) == 1, s
    assert SUBMISSIONS and SUBMISSIONS[-1]["first_name"] == "Sam"
    assert "Kubernetes" not in json.dumps(SUBMISSIONS[-1])
    report = open(s["report"]).read()
    assert "Submitted" in report and "Widgets Ltd" in report


def test_consent_gate_rerendered_select_and_hidden_upload(server, workspace):
    """The CDW/Jobvite failure: the consent dropdown was re-rendered so filling it timed
    out, "I Accept" was never clicked, and the CV upload is behind a menu."""
    SUBMISSIONS.clear()
    app = make_app(workspace, allow_generated=True)
    job = app.add_text("Automate Linux with Terraform on AWS. " * 30, "DevOps Engineer", "Widgets Ltd",
                       url=server + "/jv/job/1")
    app.db.set(job.id, status="matched")
    app.tailor(job.id)
    app.db.set(job.id, status="approved")
    res = app.apply(job.id, submit=True, interactive=False)
    assert res.status == "submitted", (res.notes, res.log)
    s = SUBMISSIONS[-1]
    assert s["first_name"] == "Sam" and s["email"] == "sam@example.com"
    assert s["resume"]["filename"] == "Sam_Example_CV.pdf" and s["resume"]["size"] > 1000


def test_autopilot_applies_as_soon_as_a_job_matches(server, workspace):
    """Each good match is submitted straight after scoring, before the rest are scored."""
    SUBMISSIONS.clear()
    order = []
    def llm(system, user):
        if "recruiter" in system:
            order.append("score")
        return fake_claude(system, user)
    app = make_app(workspace, allow_generated=True)
    app._llm = FakeLLM(llm)
    app.cfg.set("sources.adzuna.enabled", False)
    app.cfg.set("sources.reed.enabled", False)
    for i in range(2):
        app.add_text("Automate Linux with Terraform on AWS. " * 30, f"DevOps Engineer {i}", f"Co{i}",
                     url=server + f"/job/{i + 10}", location="Peterborough")
    real_apply = app.apply
    def apply(job_id, **kw):
        order.append("apply")
        return real_apply(job_id, **kw)
    app.apply = apply
    s = app.autopilot([], delay=lambda cfg: None)
    assert len(s["submitted"]) == 2, s
    assert order == ["score", "apply", "score", "apply"]


def test_job_board_advert_clicks_apply_not_the_alert_form(server, workspace):
    """The Adzuna bug: it filled the 'email me similar jobs' box on the advert, clicked
    it, read "No, thanks" as a thank-you and logged the job as applied."""
    SUBMISSIONS.clear(); OTHER_GETS.clear()
    app = make_app(workspace, allow_generated=True)
    job = app.add_text("First-line IT support. " * 40, "IT Support", "Stoke Park Ltd",
                       url=server + "/board/1", location="Peterborough")
    app.db.set(job.id, status="matched")
    app.tailor(job.id)
    app.db.set(job.id, status="approved")
    res = app.apply(job.id, submit=True, interactive=False)
    assert OTHER_GETS == [], OTHER_GETS
    assert res.status == "submitted", (res.notes, res.log)
    assert SUBMISSIONS[-1]["first_name"] == "Sam" and SUBMISSIONS[-1]["resume"]["size"] > 1000


def test_a_page_with_no_application_form_is_never_submitted(server, workspace):
    SUBMISSIONS.clear(); OTHER_GETS.clear()
    app = make_app(workspace, allow_generated=True)
    page = BOARD.replace('<a href="/apply">Apply for this job</a>', "")
    job = app.add_text("First-line IT support. " * 40, "IT Support", "Co", url=server + "/board-noapply/1",
                       location="Peterborough")
    H.extra = {"/board-noapply": page}
    app.db.set(job.id, status="matched")
    app.tailor(job.id)
    app.db.set(job.id, status="approved")
    res = app.apply(job.id, submit=True, interactive=False)
    assert res.status != "submitted" and OTHER_GETS == [] and SUBMISSIONS == []


def _apply(server, workspace, path, title="IT Support Analyst"):
    SUBMISSIONS.clear(); OTHER_GETS.clear()
    app = make_app(workspace, allow_generated=True)
    job = app.add_text("First-line IT support. " * 40, title, "Co", url=server + path, location="Peterborough")
    app.db.set(job.id, status="matched")
    app.tailor(job.id)
    app.db.set(job.id, status="approved")
    return app.apply(job.id, submit=True, interactive=False)


def test_reed_style_quick_apply_with_invisible_recaptcha(server, workspace):
    res = _apply(server, workspace, "/reed/1")
    assert res.status == "submitted", (res.notes, SUBMISSIONS, OTHER_GETS)
    assert SUBMISSIONS[-1].get("quick") == "1" and OTHER_GETS == []


def test_popup_covering_the_apply_link(server, workspace):
    res = _apply(server, workspace, "/covered/1")
    assert res.status == "submitted", (res.notes, res.log)
    assert SUBMISSIONS[-1]["first_name"] == "Sam" and OTHER_GETS == []


def test_site_that_blocks_the_browser_is_reported(server, workspace):
    res = _apply(server, workspace, "/blocked/1")
    assert res.status == "needs_manual" and SUBMISSIONS == []
    assert any("blocked the automated browser" in n and "jobapplier login" in n for n in res.notes), res.notes


def test_sign_ins_survive_closing_the_browser(server, workspace):
    """Reed signed you out on every run: Chrome drops session cookies when it closes."""
    from jobapplier.browser import launch
    app = make_app(workspace, allow_generated=True)
    with launch(app.cfg, headless=True) as ctx:
        ctx.new_page().goto(server + "/setcookie")
        assert any(c["name"] == "session" for c in ctx.cookies())
    with launch(app.cfg, headless=True) as ctx:
        assert any(c["name"] == "session" and c["value"] == "abc123" for c in ctx.cookies())


def test_autopilot_with_fixed_cvs_uses_no_ai_for_cvs(server, workspace):
    import json
    SUBMISSIONS.clear()
    calls = []
    def llm(system, user):
        calls.append(system[:40])
        return fake_claude(system, user)
    app = make_app(workspace, allow_generated=True)
    app._llm = FakeLLM(llm)
    app.cfg.set("cv.mode", "fixed")
    app.cfg.set("sources.adzuna.enabled", False)
    app.cfg.set("sources.reed.enabled", False)
    (app.cfg.home / "cv.variants.json").write_text(json.dumps({"variants": [
        {"name": "DevOps", "match_titles": [], "headline": "Junior DevOps Engineer",
         "letter": "Dear Hiring Manager, I'm applying for {title} at {company}. {name}"}]}))
    app.add_text("Automate Linux with Terraform on AWS. " * 30, "DevOps Engineer", "Co",
                 url=server + "/job/77", location="Peterborough")
    s = app.autopilot([], delay=lambda cfg: None)
    assert len(s["submitted"]) == 1, s
    assert not any("tailor" in c.lower() or "cv" in c.lower() for c in calls if "recruiter" not in c), calls
    assert SUBMISSIONS[-1]["resume"]["filename"] == "Sam_Example_CV.pdf"


def test_ready_made_cv_is_sent_as_it_is(server, workspace):
    import json
    SUBMISSIONS.clear()
    app = make_app(workspace, allow_generated=True)
    app.cfg.set("cv.mode", "fixed")
    app.cfg.set("sources.adzuna.enabled", False)
    app.cfg.set("sources.reed.enabled", False)
    mine = b"%PDF-1.4 my own finished CV"
    (app.cfg.home / "My_CV.pdf").write_bytes(mine)
    app.cfg.set("cv.file", "My_CV.pdf")
    (app.cfg.home / "cv.variants.json").write_text(json.dumps({"variants": [
        {"name": "DevOps", "match_titles": [], "letter": "Dear Hiring Manager, re {title}. {name}"}]}))
    app.add_text("Automate Linux with Terraform on AWS. " * 30, "DevOps Engineer", "Co",
                 url=server + "/job/77", location="Peterborough")
    s = app.autopilot([], delay=lambda cfg: None)
    assert len(s["submitted"]) == 1, s
    assert SUBMISSIONS[-1]["resume"]["filename"] == "Sam_Example_CV.pdf"
    assert SUBMISSIONS[-1]["resume"]["size"] == len(mine)  # the file itself, not a rebuilt one


def test_closed_advert_landing_on_other_jobs_is_not_applied(server, workspace):
    """A closed advert redirected to a list of other jobs: the one-click window there is
    for someone else's job, so nothing may be sent."""
    SUBMISSIONS.clear()
    res = _apply(server, workspace, "/reed/1", title="Senior Kubernetes Platform Lead")
    assert res.status != "submitted" and SUBMISSIONS == [], res.notes
    assert any("different job" in n for n in res.notes), res.notes
