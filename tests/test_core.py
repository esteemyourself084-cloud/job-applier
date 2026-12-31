import json

from pypdf import PdfReader

from jobapplier import render, sources
from jobapplier.db import DB
from jobapplier.llm import FakeLLM, extract_json
from jobapplier.models import Job
from jobapplier.rules import best_option, plan_rule
from jobapplier.sources import greenhouse, lever, webpage
from jobapplier.tailor import build_cv, tailor, unsupported

JOB = Job(source="web", title="DevOps Engineer", company="Widgets", url="https://x.test/j/1",
          location="Cambridge", description="We need AWS, Terraform, Kubernetes and CI/CD experience.")


def test_unsupported_catches_invented_claims(profile):
    assert unsupported("Managed 40 Linux servers with Nagios", profile) == []
    assert "Kubernetes" in unsupported("Ran Kubernetes clusters for 40 services", profile)
    assert "200" in unsupported("Managed 200 Linux servers", profile)
    assert unsupported("Built pipelines with GitHub Actions", profile) == []
    assert unsupported("Built CI/CD pipelines with GitHub Actions", profile) == ["CI/CD"]  # not in master
    # kubernetes lower-case is still caught via the tech lexicon
    assert "kubernetes" in [x.lower() for x in unsupported("deployed apps on kubernetes", profile)]


def test_build_cv_reverts_fabrication(profile, workspace):
    raw = {
        "headline": "Senior Kubernetes Architect",
        "summary": "DevOps engineer automating Linux infrastructure with Terraform on AWS.",
        "experience": [{"id": "exp1", "bullets": [
            {"text": "Managed 40 Linux servers, monitoring with Nagios", "source": 1},
            {"text": "Operated Kubernetes clusters serving 2 million users", "source": 2},
        ]}],
        "projects": [{"id": "proj1", "bullets": [{"text": "Built a shell in C with pipes", "source": 0}]},
                     {"id": "made-up"}],
        "skills": {"Cloud": ["AWS", "Kubernetes", "Terraform"], "Languages": ["Python"]},
        "gaps": ["Kubernetes"],
    }
    cv, rep = build_cv(raw, profile, workspace)
    assert cv["headline"] == "DevOps Engineer"           # inflated headline rejected
    exp1 = cv["experience"][0]["bullets"]
    assert "Managed 40 Linux servers, monitoring with Nagios" in exp1
    assert MASTER_BULLET in exp1                          # fabricated bullet -> original
    assert not any("Kubernetes" in b for b in exp1)
    assert cv["experience"][1]["company"] == "Shop Co"   # every real role kept
    assert "Kubernetes" in rep["dropped_skills"]
    assert cv["skills"]["Cloud"] == ["AWS", "Terraform"]
    assert [p["id"] for p in cv["projects"]] == ["proj1"]
    assert cv["basics"]["email"] == "sam@example.com"


MASTER_BULLET = "Built a GitHub Actions pipeline to test and deploy internal tools"


def test_tailor_fixes_letter(profile, workspace):
    def handler(system, user):
        if "Rewrite it" in user:
            return "Dear Hiring Manager,\n\nI automate Linux infrastructure with Terraform on AWS.\n\nSam Example"
        return {"summary": "", "experience": [], "skills": {},
                "cover_letter": "Dear Hiring Manager,\n\nI have 10 years of Kubernetes experience.\n\nSam Example"}
    t = tailor(JOB, profile, FakeLLM(handler), workspace)
    assert "Kubernetes" not in t.letter and "Terraform" in t.letter
    assert t.cv["experience"][0]["bullets"]  # fell back to master bullets


def test_extract_json():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": [1, 2]} hope that helps') == {"a": [1, 2]}


def test_jsonld_parse():
    html = """<html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@graph":[{"@type":"WebPage"},{"@type":"JobPosting",
     "title":"Cloud Engineer","hiringOrganization":{"@type":"Organization","name":"Monzo"},
     "jobLocation":{"@type":"Place","address":{"addressLocality":"London","addressCountry":"GB"}},
     "description":"<p>Build things.</p><ul><li>AWS</li><li>Go</li></ul>","datePosted":"2026-11-30"}]}
    </script></head><body></body></html>"""
    j = webpage.parse_html(html, "https://www.linkedin.com/jobs/view/123?trk=abc&refId=x")
    assert (j.title, j.company, j.location) == ("Cloud Engineer", "Monzo", "London, GB")
    assert "- AWS" in j.description
    assert j.url == "https://www.linkedin.com/jobs/view/123"


class StubHTTP:
    def __init__(self, routes):
        self.routes = routes

    def get(self, url, **kw):
        data = next(v for k, v in self.routes.items() if k in url)
        text = data if isinstance(data, str) else json.dumps(data)
        return type("R", (), {"json": lambda self: data, "text": text})()


def test_board_sources_and_filters(workspace):
    workspace.set("sources.greenhouse.boards", ["acme"])
    workspace.set("sources.lever.companies", ["beta"])
    http = StubHTTP({
        "greenhouse.io": {"jobs": [
            {"id": 1, "title": "Senior DevOps Engineer", "location": {"name": "London, UK"},
             "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "content": "&lt;p&gt;Hi&lt;/p&gt;",
             "updated_at": "2099-01-01T00:00:00Z"},
            {"id": 2, "title": "Accountant", "location": {"name": "London"}, "absolute_url": "u2", "content": ""},
            {"id": 3, "title": "DevOps Engineer", "location": {"name": "Berlin"}, "absolute_url": "u3", "content": ""},
        ]},
        "lever.co": [{"id": "x", "text": "Platform Engineer", "categories": {"location": "Remote"},
                      "hostedUrl": "https://jobs.lever.co/beta/x", "descriptionPlain": "Hello", "lists": []}],
    })
    jobs = sources.fetch_all(workspace, http, log=lambda *_: None)
    titles = sorted(j.title for j in jobs)
    assert titles == ["Platform Engineer", "Senior DevOps Engineer"]
    lv = next(j for j in jobs if j.source == "lever")
    assert lv.apply_url == "https://jobs.lever.co/beta/x/apply"


def test_db_dedupes_cross_posts(tmp_path):
    db = DB(tmp_path / "j.db")
    a = Job(source="adzuna", external_id="1", title="DevOps Engineer", company="Acme", url="u1", location="Leeds")
    b = Job(source="reed", external_id="9", title="DevOps  engineer", company="ACME", url="u2", location="Leeds, West Yorkshire")
    assert db.add_job(a) and not db.add_job(b) and not db.add_job(a)


def test_rules(profile):
    f = lambda label, kind="text", **kw: {"id": "f1", "kind": kind, "label": label, "value": "", **kw}
    files = {"cv_pdf": "/tmp/cv.pdf", "letter_pdf": "/tmp/l.pdf"}
    assert plan_rule(f("First Name*"), profile, files, "")["value"] == "Sam"
    assert plan_rule(f("Last name"), profile, files, "")["value"] == "Example"
    assert plan_rule(f("LinkedIn Profile"), profile, files, "")["value"] == "https://linkedin.com/in/sam"
    assert plan_rule(f("Resume/CV", "file"), profile, files, "")["value"] == "/tmp/cv.pdf"
    assert plan_rule(f("Cover Letter", "file"), profile, files, "")["value"] == "/tmp/l.pdf"
    yn = [{"label": "Yes", "value": "1"}, {"label": "No", "value": "0"}]
    assert plan_rule(f("Will you now or in future require visa sponsorship?", "radio", options=yn),
                     profile, files, "")["value"] == "No"
    assert plan_rule(f("Are you legally entitled to work in the UK?", "select", options=yn),
                     profile, files, "")["value"] == "Yes"
    # salary blank in answers -> must ask, never guess
    assert plan_rule(f("Expected salary"), profile, files, "")["action"] == "ask"
    g = [{"label": "Male", "value": "m"}, {"label": "Female", "value": "f"},
         {"label": "Prefer not to say", "value": "x"}]
    p = plan_rule(f("Gender", "select", options=g), profile, files, "")
    assert p["value"] == "Prefer not to say"
    assert plan_rule(f("Ethnicity (optional)", "text"), profile, files, "")["action"] == "skip"
    assert plan_rule(f("Why do you want this job?", "textarea"), profile, files, "") is None
    assert best_option(yn, "yes") == 0 and best_option(g, "female") == 1


def test_render(profile, tmp_path):
    cv = {"basics": profile.basics, "headline": "DevOps Engineer", "summary": "Hi – “quotes” & <tags>",
          "skills": profile.cv["skills"], "experience": profile.cv["experience"],
          "projects": profile.cv["projects"], "education": profile.cv["education"],
          "certifications": profile.cv["certifications"]}
    pdf = render.cv_pdf(cv, tmp_path / "cv.pdf")
    text = "".join(p.extract_text() for p in PdfReader(str(pdf)).pages)
    assert "Sam Example" in text and "Acme Ltd" in text and "<tags>" in text
    render.cv_docx(cv, tmp_path / "cv.docx")
    render.letter_pdf("Dear Hiring Manager,\n\nHello.\n\nSam", profile.basics, tmp_path / "l.pdf")
    assert (tmp_path / "cv.docx").stat().st_size > 1000


def test_dob_and_saved_diversity_answers():
    import datetime as dt
    from jobapplier.profile import Profile, age_from
    assert age_from("01/01/2000", dt.date(2017, 12, 31)) == 17
    assert age_from("01/01/2000", dt.date(2018, 1, 1)) == 18
    young = Profile({"basics": {"name": "A B"}}, {"date_of_birth": "01/01/2000", "over_18": "Yes"})
    assert young.answers["over_18"] == ("Yes" if age_from("01/01/2000") >= 18 else "No")
    p = Profile({"basics": {"name": "A B"}}, {"eeo_disability": "No", "eeo_veteran": "No",
                                              "date_of_birth": "01/01/2000"})
    f = lambda label, kind="select", **kw: {"id": "f1", "kind": kind, "label": label, "value": "", **kw}
    vet = [{"label": "I am a protected veteran", "value": "a"},
           {"label": "I am not a protected veteran", "value": "b"},
           {"label": "I don't wish to answer", "value": "c"}]
    assert plan_rule(f("Veteran status", options=vet), p, {}, "")["value"] == "No"
    assert best_option(vet, "No") == 1
    dis = [{"label": "Yes", "value": "y"}, {"label": "No", "value": "n"}, {"label": "Prefer not to say", "value": "x"}]
    assert plan_rule(f("Do you consider yourself to have a disability?", options=dis), p, {}, "")["value"] == "No"
    assert plan_rule(f("Date of birth", "date"), p, {}, "")["value"] == "01/01/2000"
    assert plan_rule(f("Gender", options=dis), p, {}, "")["value"] == "Prefer not to say"


def test_more_ats_sources(workspace):
    workspace.set("sources.ashby.boards", ["acme"])
    workspace.set("sources.workable.boards", ["wco"])
    workspace.set("sources.smartrecruiters.boards", ["SRCo"])
    workspace.set("sources.jobvite.boards", [{"name": "cdw", "locations": ["Peterborough"], "all_titles": True}])
    jobvite_html = """<table><tr><td class="jv-job-list-name"><a href="/cdw/job/oAVAtfwi">Service Delivery Associate</a></td>
      <td class="jv-job-list-location">Hybrid Remote, Peterborough, England</td></tr>
      <tr><td><a href="/cdw/job/zzz11111">Account Manager</a></td><td class="jv-job-list-location">London, England</td></tr></table>"""
    http = StubHTTP({
        "api.ashbyhq.com": {"jobs": [{"id": "1", "title": "Junior DevOps Engineer", "location": "London",
                                      "isRemote": True, "jobUrl": "https://jobs.ashbyhq.com/acme/1",
                                      "applyUrl": "https://jobs.ashbyhq.com/acme/1/application",
                                      "descriptionPlain": "AWS"}]},
        "workable.com": {"name": "W Co", "jobs": [{"title": "Cloud Engineer", "shortcode": "AB1", "city": "Cambridge",
                                                   "country": "United Kingdom", "description": "<p>Linux</p>"}]},
        "smartrecruiters.com": {"content": [{"id": "77", "name": "Platform Engineer",
                                             "location": {"city": "Peterborough", "country": "gb"}}]},
        "jobvite.com": jobvite_html,
    })
    jobs = {j.source: j for j in sources.fetch_all(workspace, http, log=lambda *_: None)}
    assert jobs["ashby"].apply_url.endswith("/application") and "Remote" in jobs["ashby"].location
    assert jobs["workable"].company == "W Co" and jobs["workable"].url.endswith("/j/AB1/")
    assert jobs["smartrecruiters"].url == "https://jobs.smartrecruiters.com/SRCo/77"
    jv = [j for j in sources.fetch_all(workspace, http, log=lambda *_: None) if j.source == "jobvite"]
    assert [j.title for j in jv] == ["Service Delivery Associate"]   # any title, Peterborough only
    assert jv[0].apply_url == "https://jobs.jobvite.com/cdw/job/oAVAtfwi/apply" and jv[0].company == "CDW"


def test_recruitee_source(workspace):
    workspace.set("sources.recruitee.boards", ["azmtalent"])
    workspace.set("location_rules", [{"name": "gulf", "places": ["gulf"], "min_salary_gbp": 0}])
    http = StubHTTP({"recruitee.com": {"offers": [
        {"id": 5, "title": "DevOps Engineer", "location": "Riyadh, Saudi Arabia", "careers_url": "https://azmtalent.recruitee.com/o/devops",
         "careers_apply_url": "https://azmtalent.recruitee.com/o/devops/c/new", "description": "<p>AWS</p>", "company_name": "AZM"},
        {"id": 6, "title": "DevOps Engineer", "location": "Berlin, Germany", "careers_url": "x"}]}})
    jobs = sources.fetch_all(workspace, http, log=lambda *_: None)
    assert [j.company for j in jobs] == ["AZM"] and jobs[0].apply_url.endswith("/c/new")



def test_only_real_deal_breakers_skip(workspace):
    from jobapplier import matcher
    workspace.set("preferences.deal_breakers", ["apprenticeship", "requires active SC/DV security clearance"])
    workspace.set("matching.min_score", 20)
    m = lambda *d: {"score": 45, "deal_breakers": list(d)}
    # soft complaints from the model no longer veto a job
    assert matcher.decide(m("Candidate is a Junior/Entry-level profile; role requires 3+ years"), workspace) == "matched"
    assert matcher.decide(m("Location: job is in Glasgow, candidate is in Peterborough"), workspace) == "matched"
    assert matcher.decide(m("Salary not stated (candidate requires £40,000/yr)"), workspace) == "matched"
    assert matcher.decide(m("Candidate lacks AZ-104 and SC-300 certifications"), workspace) == "matched"
    # real blockers still do
    assert matcher.decide(m("Requires active SC clearance (candidate does not have it)"), workspace) == "skipped"
    assert matcher.decide(m("Language mismatch: job requires Mandarin"), workspace) == "skipped"
    assert matcher.decide(m("Self-funded training programme, not a job"), workspace) == "skipped"
    assert matcher.decide(m("This is an apprenticeship"), workspace) == "skipped"
    assert matcher.decide(m("Requires a full UK driving licence"), workspace) == "skipped"
    assert matcher.decide({"score": 10, "deal_breakers": []}, workspace) == "skipped"


def test_target_role_hit_support_roles():
    from jobapplier.matcher import target_role_hit as h
    roles = ["Junior DevOps Engineer", "IT Support", "1st/2nd/first/second Line Support", "Service Desk", "Helpdesk"]
    assert h("2nd Line IT Support Analyst", roles) == "IT Support"
    assert h("First Line Support Engineer", roles) == "1st/2nd/first/second Line Support"
    assert h("Helpdesk Technician", roles) == "Helpdesk"
    assert h("Customer Support Advisor", roles) == ""
    assert h("Senior Accountant", roles) == ""


def test_single_option_required_select_is_chosen(profile):
    from jobapplier.rules import plan_rule
    f = {"id": "f0", "kind": "select", "label": "Location of Residence and Language:", "required": True, "value": "",
         "options": [{"label": "Select your location of residence and language", "value": ""},
                     {"label": "Global - English", "value": "g1"}]}
    p = plan_rule(f, profile, {}, "")
    assert p["action"] == "choose" and p["index"] == 1


def test_fixed_cv_versions(workspace, profile):
    import json
    from jobapplier import fixedcv
    from jobapplier.models import Job
    (workspace.home / "cv.variants.json").write_text(json.dumps({"variants": [
        {"name": "IT Support", "match_titles": ["IT Support", "Service Desk"], "headline": "IT Support",
         "summary": "Support person.", "letter": "Dear {company}, re {title}. {name}"},
        {"name": "DevOps", "match_titles": [], "headline": "Junior DevOps Engineer", "letter": "Hi {company}"}]}))
    t = fixedcv.build(Job(source="t", title="2nd Line IT Support Analyst", company="Acme", url="u", description="x"), profile, workspace)
    assert t.report["version"] == "IT Support" and t.cv["headline"] == "IT Support"
    assert t.cv["summary"] == "Support person." and t.letter.startswith("Dear Acme, re 2nd Line IT Support Analyst.")
    assert t.cv["experience"] == profile.cv["experience"]  # nothing invented or dropped
    t = fixedcv.build(Job(source="t", title="Platform Engineer", company="Acme", url="u", description="x"), profile, workspace)
    assert t.report["version"] == "DevOps" and t.cv["summary"] == profile.cv["summary"]



def test_repair_keeps_one_click_applications(workspace):
    """Reed one-click sends upload no CV and fill no name; the repair must not undo them."""
    from jobapplier.pipeline import App
    from jobapplier.db import DB
    app = App.__new__(App); app.cfg = workspace; app.echo = lambda *a: None
    app.db = DB(workspace.home / "t.db")
    job = app.db  # noqa
    from jobapplier.models import Job
    j = Job(source="t", title="T", company="C", url="https://www.reed.co.uk/jobs/x/1")
    app.db.add_job(j)
    app.db.set(j.id, status="applied", out_dir=str(workspace.home))
    (workspace.home / "apply_log.json").write_text('{"fields": [{"field": "town or postcode", "action": "fill"}]}')
    app.db.con.execute("INSERT INTO applications (job_id, at, mode, result, notes) VALUES (?,?,?,?,?)",
                       (j.id, "2026-12-09T21:58:47+00:00", "auto", "not_sent", "filled a job-board alert form"))
    app.db.con.execute("INSERT INTO applications (job_id, at, mode, result, notes) VALUES (?,?,?,?,?)",
                       (j.id, "2026-12-16T12:40:00+00:00", "auto", "submitted", ""))
    app.db.con.commit()
    app.repair_false_submissions()
    res = [r[0] for r in app.db.con.execute("SELECT result FROM applications ORDER BY at")]
    assert res == ["submitted", "submitted"]
    assert app.db.get(j.id)["status"] == "applied"


def test_training_schemes_and_copies_of_one_advert(workspace):
    from jobapplier import matcher
    from jobapplier.db import DB
    from jobapplier.models import Job
    from jobapplier.pipeline import App
    assert matcher.training_scheme("DevOps Engineer Practicum | No experience needed (Ref: 7501)")
    assert matcher.training_scheme("Trainee IT Field Service Engineer - Full Training Provided")
    assert not matcher.training_scheme("Junior DevOps Engineer")
    assert not matcher.training_scheme("Graduate IT Support Technician")
    app = App.__new__(App); app.cfg = workspace; app.echo = lambda *a: None
    app.db = DB(workspace.home / "t2.db")
    a = Job(source="t", title="IT Support Analyst", company="Acme Ltd", url="https://x/1", location="Leeds")
    b = Job(source="t", title="IT Support Analyst", company="Acme Ltd", url="https://x/2", location="York")
    c = Job(source="t", title="Service Desk Analyst", company="Acme Ltd", url="https://x/3", location="York")
    for j in (a, b, c):
        app.db.add_job(j)
    app.db.log_application(a.id, "auto", "needs_manual", "login")
    assert app.attempted_elsewhere(app.db.get(b.id))      # same advert, other town
    assert not app.attempted_elsewhere(app.db.get(a.id))  # its own retry is allowed
    assert not app.attempted_elsewhere(app.db.get(c.id))  # a different job
