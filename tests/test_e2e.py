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
