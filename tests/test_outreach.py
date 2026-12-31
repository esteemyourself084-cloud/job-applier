import json

from jobapplier.outreach import Outreach, emails_in
from jobapplier.pipeline import App


def make_app(workspace):
    return App(workspace, llm=None, echo=lambda *a: None)


def _variants(app):
    (app.cfg.home / "cv.variants.json").write_text(json.dumps({"variants": [
        {"name": "DevOps", "match_titles": [], "headline": "Junior DevOps Engineer", "letter": "Hi {company}"}]}))


class FakeSMTP:
    sent = []
    def login(self, u, p): self.user = u
    def send_message(self, m):
        if "bounce" in m["To"]:
            raise RuntimeError("550 no such user")
        FakeSMTP.sent.append(m)
    def quit(self): pass


def test_emails_in_skips_job_boards_and_noreply():
    text = ("Email your CV to jane.doe@agency.co.uk or apply via Reed. Contact noreply@agency.co.uk, "
            "privacy@agency.co.uk, someone@gmail.com, jobs@reed.co.uk. JANE.DOE@agency.co.uk.")
    assert emails_in(text) == ["jane.doe@agency.co.uk"]
    assert emails_in("If you require reasonable adjustments please contact talent@acme.co.uk") == []
    assert emails_in("Applicants requiring accommodation may contact team@acme.co.uk") == []


def test_outreach_previews_then_sends_once(workspace, monkeypatch):
    app = make_app(workspace)
    _variants(app)
    j = app.add_text("DevOps role. Please email your CV to hiring@acme-cloud.co.uk. " * 3, "DevOps Engineer",
                     "Acme Cloud", url="https://example.org/j/1", location="Peterborough")
    other = app.add_text("Chef wanted, email chef@kitchen.co.uk", "Head Chef", "Kitchen", url="https://example.org/j/2",
                         location="Peterborough")
    app.db.set(j.id, status="matched")
    app.db.set(other.id, status="matched")
    (app.cfg.home / "outreach.csv").write_text("email,company,note\njobs@codethink.co.uk,Codethink,careers page\n"
                                               "bounce@nowhere.co.uk,Nowhere,\n")
    o = Outreach(app)
    s = o.run(send=False)
    assert s["waiting"] == 3            # the chef advert is not a target role
    assert "hiring@acme-cloud.co.uk" in open(s["preview"]).read()
    try:
        o.run(send=True)
        raise AssertionError("must refuse while outreach is disabled")
    except RuntimeError as e:
        assert "outreach.enabled" in str(e)
    app.cfg.set("outreach.enabled", True)
    monkeypatch.setenv("GMAIL_ADDRESS", "me@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    FakeSMTP.sent = []
    s = o.run(send=True, smtp_factory=FakeSMTP, delay=lambda: None)
    assert len(s["sent"]) == 2 and len(s["failed"]) == 1
    m = next(m for m in FakeSMTP.sent if m["To"] == "hiring@acme-cloud.co.uk")
    assert m["Subject"].startswith("Application: DevOps Engineer")
    assert any(p.get_filename().endswith(".pdf") for p in m.iter_attachments())
    body = m.get_body().get_content()
    assert "Acme Cloud" in body and "won't email again" in body
    # never twice: a second run only retries the address that failed
    FakeSMTP.sent = []
    s = o.run(send=True, smtp_factory=FakeSMTP, delay=lambda: None)
    assert s["sent"] == [] and FakeSMTP.sent == []


def test_outreach_daily_cap(workspace, monkeypatch):
    app = make_app(workspace)
    _variants(app)
    app.cfg.set("outreach.enabled", True)
    app.cfg.set("outreach.daily_cap", 2)
    (app.cfg.home / "outreach.csv").write_text("email,company\n" + "".join(f"a{i}@co{i}.co.uk,Co{i}\n" for i in range(5)))
    monkeypatch.setenv("GMAIL_ADDRESS", "me@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    FakeSMTP.sent = []
    s = Outreach(app).run(send=True, smtp_factory=FakeSMTP, delay=lambda: None)
    assert len(s["sent"]) == 2
    s = Outreach(app).run(send=True, smtp_factory=FakeSMTP, delay=lambda: None)
    assert len(s["sent"]) == 0 and s["waiting"] == 3
