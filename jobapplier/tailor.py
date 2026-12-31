"""Tailor the master CV + cover letter to one job, then verify nothing was invented.

Safety design: the model never writes the CV structure. Employers, titles, dates,
education and contact details are always copied from the master CV. The model only
chooses/rewords bullets, orders skills and writes the summary/letter, and every
piece of text it returns is checked against the master CV:
  * any number (e.g. "40%", "12 engineers") must already exist in the master CV
  * any capitalised term or known tech keyword (e.g. "Kubernetes") must exist there too
Bullets that fail fall back to the original master bullet; skills that fail are dropped.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .models import Job
from .profile import TOKEN, Profile, word_set

TECH = set("""
aws azure gcp kubernetes k8s docker terraform ansible puppet chef jenkins gitlab github circleci
argocd argo helm prometheus grafana datadog splunk elk elasticsearch kibana logstash nagios
python golang java javascript typescript node nodejs ruby php rust scala kotlin bash powershell
linux windows ubuntu rhel centos nginx apache kafka rabbitmq redis postgres postgresql mysql
mongodb dynamodb cassandra snowflake spark hadoop airflow lambda ec2 s3 eks ecs aks gke
cloudformation bicep pulumi vault consul nomad openshift istio linkerd serverless react angular
vue django flask fastapi spring graphql rest grpc sql nosql itil scrum agile kanban jira
confluence servicenow sre devsecops mlops cissp ccna ccnp cka ckad comptia vmware hyper-v
selenium cypress pytest junit sonarqube snyk trivy owasp oauth saml ldap active-directory
""".split())

ALLOW = {"i", "uk", "cv", "ii", "iii", "ltd", "plc", "inc", "llc", "dear", "hiring", "manager",
         "team", "regards", "kind", "yours", "sincerely", "faithfully", "best", "thank", "you",
         "english", "british"}

SYSTEM = """You tailor CVs for real job applications. Your absolute rule: NEVER invent anything.
Use only facts present in the candidate's master CV (and extra_facts). You may:
- choose and reorder the most relevant bullets for each role
- reword a bullet for clarity and to use the job's terminology, ONLY when the master CV supports it
- reorder skills so the most relevant come first, and drop irrelevant ones
- write a short summary and cover letter grounded in the master CV
You must NOT: add skills, tools, certifications, employers, titles, dates, numbers or metrics
that are not in the master CV; inflate seniority or scope; claim experience the job wants but
the candidate lacks. List those missing requirements in "gaps" instead.
Style: concise, ATS-friendly plain text, strong action verbs, British English, no emojis,
no buzzword stuffing."""

USER = """MASTER CV (JSON):
{cv}

TARGET JOB:
{job}

Work in this order:
1. List the job's requirements (must-haves first, then nice-to-haves), using the advert's own wording.
2. For each requirement, find the strongest TRUE evidence in the master CV (a bullet, project,
   skill, qualification or extra fact), or mark it as a gap.
3. Build the CV around that map: put the bullets that prove must-haves first in each role,
   reword them with the advert's terminology where the CV genuinely supports it, put matching
   skills first, and pick the projects that cover the most requirements.
4. The summary and cover letter must speak directly to the top 3-4 requirements this candidate
   can evidence, name the company and role, and mention the specific proof. Never mention gaps.

Return JSON exactly in this shape:
{{
  "requirements": [{{"requirement": "...", "must_have": true|false, "evidence": "<what in the CV proves it, or empty if gap>"}}],
  "headline": "<short professional headline the candidate can truthfully claim>",
  "summary": "<2-3 sentences>",
  "experience": [{{"id": "<master experience id>", "bullets": [{{"text": "...", "source": <index of the master bullet it is based on>}}]}}],
  "projects": [{{"id": "<master project id>", "bullets": [{{"text": "...", "source": <index>}}]}}],
  "skills": {{"<category>": ["<skill from master CV>", ...]}},
  "keywords_covered": ["job keywords the tailored CV genuinely covers"],
  "gaps": ["job requirements the master CV does not support"],
  "cover_letter": "<{letter_words} words max, addressed 'Dear Hiring Manager,' unless a name is in the job ad, signed with the candidate's name>"
}}
Rules: include every master experience id (most relevant bullets first, at most {max_bullets} each);
include at most {max_projects} projects, only if relevant; every bullet must cite its master "source" index."""

FIX_LETTER = """This cover letter contains terms or numbers that are NOT supported by the master CV: {issues}.
Rewrite it without those claims (keep everything else). Return only the letter text.

MASTER CV: {cv}

LETTER:
{letter}"""


def unsupported(text: str, profile: Profile, extra: str = "") -> list[str]:
    """Return terms/numbers in `text` that do not appear in the master CV (or `extra`)."""
    if not text:
        return []
    allowed_words = profile.words | word_set(extra.lower())
    corpus_nums = set(re.findall(r"\d+(?:\.\d+)?", (profile.corpus + " " + extra.lower()).replace(",", "")))
    issues: list[str] = []
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        plain = n.replace(",", "").rstrip(".")
        if plain and plain not in corpus_nums:
            issues.append(n)
    for m in TOKEN.finditer(text):
        w = m.group()
        low = w.lower()
        if len(w) < 2 or w.isdigit() or low in ALLOW:
            continue
        prev = text[:m.start()].rstrip()
        sentence_start = not prev or prev[-1] in ".!?:;\n•-–—("
        capital = w[0].isupper() or any(c.isupper() for c in w[1:])
        is_tech = low in TECH
        if not (is_tech or (capital and not sentence_start)):
            continue
        parts = [p for p in re.split(r"[/._-]", low) if p]
        if low in allowed_words or (parts and all(p in allowed_words for p in parts)):
            continue
        issues.append(w)
    seen, out = set(), []
    for i in issues:
        if i.lower() not in seen:
            seen.add(i.lower())
            out.append(i)
    return out


@dataclass
class Tailored:
    cv: dict
    letter: str
    report: dict = field(default_factory=dict)


def _bullets(raw_bullets, master_bullets, profile, report, where, max_n):
    out = []
    for b in (raw_bullets or [])[:max_n]:
        text = str((b.get("text") if isinstance(b, dict) else b) or "").strip()
        src = b.get("source") if isinstance(b, dict) else None
        orig = master_bullets[src] if isinstance(src, int) and 0 <= src < len(master_bullets) else None
        bad = unsupported(text, profile)
        if not text:
            continue
        if bad:
            report["replaced_bullets"].append({"where": where, "text": text, "unsupported": bad,
                                               "used_original": bool(orig)})
            if orig:
                out.append(orig)
        else:
            out.append(text)
    dedup = list(dict.fromkeys(out))
    return dedup or master_bullets[:3]


def build_cv(raw: dict, profile: Profile, cfg) -> tuple[dict, dict]:
    master = profile.cv
    reqs = [r for r in raw.get("requirements", []) or [] if isinstance(r, dict) and r.get("requirement")]
    report = {"replaced_bullets": [], "dropped_skills": [], "warnings": [],
              "requirements": [{"requirement": str(r["requirement"]), "must_have": bool(r.get("must_have")),
                                "covered": bool(str(r.get("evidence") or "").strip())} for r in reqs],
              "keywords_covered": [str(x) for x in raw.get("keywords_covered", []) or []],
              "gaps": [str(x) for x in raw.get("gaps", []) or []]}
    max_b = int(cfg.get("tailoring.max_bullets_per_role", 5))
    basics = master.get("basics", {})

    headline = str(raw.get("headline") or "").strip()
    hl_words = [w for w in re.findall(r"[A-Za-z0-9+#./-]+", headline.lower()) if w not in {"and", "&", "/", "|", "-", "with"}]
    if not headline or any(w not in profile.words for w in hl_words):
        if headline:
            report["warnings"].append(f"Headline '{headline}' not supported; kept master headline")
        headline = basics.get("headline", "")

    summary = str(raw.get("summary") or "").strip()
    bad = unsupported(summary, profile)
    if bad:
        report["warnings"].append(f"Summary had unsupported terms {bad}; used master summary")
        summary = master.get("summary", "")

    raw_exp = {e.get("id"): e for e in raw.get("experience", []) or [] if isinstance(e, dict)}
    experience = []
    for m in master.get("experience", []):
        r = raw_exp.get(m["id"], {})
        entry = {k: v for k, v in m.items() if k != "bullets"}
        entry["bullets"] = _bullets(r.get("bullets"), m.get("bullets", []), profile, report, m["id"], max_b)
        experience.append(entry)

    mproj = {p["id"]: p for p in master.get("projects", [])}
    projects = []
    for r in (raw.get("projects") or [])[: int(cfg.get("tailoring.max_projects", 3))]:
        m = mproj.get(r.get("id")) if isinstance(r, dict) else None
        if not m:
            continue
        entry = {k: v for k, v in m.items() if k != "bullets"}
        entry["bullets"] = _bullets(r.get("bullets"), m.get("bullets", []), profile, report, m["id"], 4)
        projects.append(entry)

    skills = {}
    for cat, items in (raw.get("skills") or {}).items():
        keep = []
        for s in items or []:
            s = str(s).strip()
            parts = [p for p in re.split(r"[\s/._-]+", s.lower()) if p]
            if s and (s.lower() in profile.corpus or (parts and all(p in profile.words for p in parts))):
                keep.append(s)
            elif s:
                report["dropped_skills"].append(s)
        if keep:
            skills[str(cat)] = list(dict.fromkeys(keep))
    if not skills:
        skills = master.get("skills", {})

    cv = {"basics": basics, "headline": headline, "summary": summary, "skills": skills,
          "experience": experience, "projects": projects,
          "education": master.get("education", []),
          "certifications": master.get("certifications", [])}
    return cv, report


def tailor(job: Job, profile: Profile, llm, cfg) -> Tailored:
    raw = llm.json(SYSTEM, USER.format(
        cv=profile.compact(), job=job.as_prompt(),
        max_bullets=cfg.get("tailoring.max_bullets_per_role", 5),
        max_projects=cfg.get("tailoring.max_projects", 3), letter_words=300), max_tokens=8000)
    if not isinstance(raw, dict):
        raw = {}
    cv, report = build_cv(raw, profile, cfg)

    letter = ""
    if cfg.get("tailoring.cover_letter", True):
        letter = str(raw.get("cover_letter") or "").strip()
        context = f"{job.title} {job.company} {job.location}"
        bad = unsupported(letter, profile, extra=context)
        if bad:
            fixed = llm.text(SYSTEM, FIX_LETTER.format(issues=", ".join(bad), cv=profile.compact(),
                                                        letter=letter), max_tokens=1500).strip()
            still = unsupported(fixed, profile, extra=context)
            letter = fixed if len(still) < len(bad) else letter
            bad = still if len(still) < len(bad) else bad
        if bad and cfg.get("apply.mode") == "auto":
            # Unattended: never send a letter containing claims we couldn't verify.
            report["warnings"].append(f"Cover letter dropped: still mentioned {bad}, not in master CV")
            letter = ""
        elif bad:
            report["warnings"].append(f"Cover letter mentions terms not in master CV: {bad} - check before sending")
    return Tailored(cv=cv, letter=letter, report=report)


def dump(t: Tailored) -> str:
    return json.dumps({"cv": t.cv, "letter": t.letter, "report": t.report}, indent=2, ensure_ascii=False)
