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
        return type("R", (), {"json": lambda self: data, "text": json.dumps(data)})()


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
