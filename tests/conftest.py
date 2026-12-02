import json
import os
import shutil
from pathlib import Path

import pytest

from jobapplier.config import Config
from jobapplier.profile import Profile

TEMPLATES = Path(__file__).parent.parent / "jobapplier" / "templates"

MASTER = {
    "basics": {"name": "Sam Example", "headline": "DevOps Engineer", "email": "sam@example.com",
               "phone": "07700 900123", "location": "Peterborough, UK", "city": "Peterborough",
               "country": "United Kingdom",
               "links": [{"label": "LinkedIn", "url": "https://linkedin.com/in/sam"},
                         {"label": "GitHub", "url": "https://github.com/sam"}]},
    "summary": "DevOps engineer automating Linux infrastructure with Bash, Python and Terraform on AWS.",
    "experience": [
        {"id": "exp1", "company": "Acme Ltd", "title": "IT Support Engineer", "start": "Jan 2023", "end": "",
         "bullets": ["Wrote Bash scripts to automate onboarding, cutting setup time from 2 hours to 15 minutes",
                     "Managed 40 Linux servers, patching and monitoring with Nagios",
                     "Built a GitHub Actions pipeline to test and deploy internal tools"]},
        {"id": "exp2", "company": "Shop Co", "title": "Sales Assistant", "start": "2020", "end": "2022",
         "bullets": ["Handled customer queries"]},
    ],
    "projects": [{"id": "proj1", "name": "Mini shell", "tech": ["C"], "bullets": ["Built a shell in C with pipes"]}],
    "education": [{"institution": "College", "degree": "DevOps Bootcamp", "start": "2025", "end": "2026"}],
    "certifications": ["AWS Certified Cloud Practitioner"],
    "skills": {"Cloud": ["AWS", "Terraform", "Docker", "Linux"], "Languages": ["Bash", "Python", "C"],
               "Tools": ["GitHub Actions", "Nagios", "Git"]},
}

ANSWERS = {"right_to_work": "Yes", "requires_sponsorship": "No", "notice_period": "1 month",
           "privacy_consent": True, "salary_expectation": ""}


@pytest.fixture
def profile():
    return Profile(json.loads(json.dumps(MASTER)), dict(ANSWERS))


@pytest.fixture
def workspace(tmp_path):
    shutil.copy(TEMPLATES / "config.toml", tmp_path / "config.toml")
    (tmp_path / "cv.master.json").write_text(json.dumps(MASTER))
    (tmp_path / "answers.json").write_text(json.dumps(ANSWERS))
    cfg = Config.load(tmp_path)
    return cfg
