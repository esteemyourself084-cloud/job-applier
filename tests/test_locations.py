import pytest

from jobapplier.locations import check, countries_in, parse_salary, rule_for
from jobapplier.models import Job
from jobapplier.profile import Profile

RULES = [
    {"name": "Peterborough or remote", "places": ["Peterborough", "remote-uk"], "min_salary_gbp": 0},
    {"name": "rest of UK", "places": ["uk"], "min_salary_gbp": 40000},
    {"name": "Gulf", "places": ["gulf"], "min_salary_gbp": 30000},
    {"name": "Middle East", "places": ["middle-east"], "min_salary_gbp": 15000},
]


def J(loc, salary="", desc="", source="greenhouse"):
    return Job(source=source, title="DevOps Engineer", company="X", url="u", location=loc, salary=salary,
               description=desc)


def test_salary_parsing():
    assert parse_salary("£40,000–£50,000") == 50000
    assert parse_salary("£45K – £55K • Offers Equity") == 55000
    assert parse_salary("GBP 35000-38000 YEAR") == 38000
    assert parse_salary("£450 per day") == 450 * 230
    assert round(parse_salary("SAR 20,000 per month")) == round(20000 * 12 * 0.21)
    assert parse_salary("We have 25 days holiday and 3 offices") is None
    assert parse_salary("") is None


def test_countries():
    assert countries_in("Riyadh, Saudi Arabia") == ["Saudi Arabia"]
    assert countries_in("Hybrid Remote, Peterborough, England") == ["United Kingdom"]
    assert "Egypt" in countries_in("New Cairo, EG")
    assert countries_in("New York, NY") == ["Other"]          # not the UK's York
    assert countries_in("Sydney, New South Wales") == ["Other"]
    assert countries_in("York") == ["United Kingdom"]
    assert "United Kingdom" in countries_in("London / New York")


def test_rules(workspace):
    workspace.set("location_rules", RULES)
    ok = lambda job: check(job, workspace)[0]
    assert ok(J("Hybrid Remote, Peterborough, England", "£24,000"))      # home: any pay
    assert ok(J("Remote", "£28,000"))                                     # remote UK: any pay
    assert not ok(J("London, UK", "£32,000 - £36,000"))                   # UK elsewhere below 40k
    assert ok(J("Manchester", "£38,000 - £45,000"))
    assert ok(J("London", ""))                                            # pay unknown -> allowed, flagged
    assert not ok(J("Dubai, UAE", "AED 6,000 per month"))                 # ≈ £15.5k < £30k Gulf floor
    assert ok(J("Riyadh", "SAR 15,000 per month"))                        # ≈ £37.8k
    assert ok(J("Cairo, Egypt", "$2,000 per month"))                      # ≈ £19k > £15k
    assert not ok(J("Berlin, Germany", "€90,000"))                        # not in any rule
    assert not ok(J("Remote - US", "$150,000"))
    assert not ok(J("New York / Remote", "$150,000"))
    workspace.set("salary.unknown", "skip")
    assert not ok(J("London", ""))


def test_answers_by_country():
    p = Profile({"basics": {"name": "A B"}}, {"requires_sponsorship": {"uk": "No", "abroad": "Yes"},
                                              "right_to_work": {"uk": "Yes", "Saudi Arabia": "No"}})
    assert p.for_job(J("Peterborough")).answers["requires_sponsorship"] == "No"
    sa = p.for_job(J("Jeddah, Saudi Arabia")).answers
    assert sa["requires_sponsorship"] == "Yes" and sa["right_to_work"] == "No"
    assert p.for_job(J("Remote")).answers["right_to_work"] == "Yes"


@pytest.mark.parametrize("location, uk", [
    ("Cambridge, MA", False), ("Cambridge, MA USA", False), ("Cambridge, Massachusetts, United States", False),
    ("Birmingham, AL", False), ("Manchester, NH", False), ("London, Ontario", False),
    ("New York, NY; Stamford, CT", False), ("Boston, MA; Remote-Friendly", False),
    ("Cambridge, UK", True), ("Cambridge", True), ("London, New York", True), ("Cambridge, MA / London", True),
    ("London, England", True), ("Reading/Hybrid", True),
])
def test_towns_abroad_that_share_a_uk_name(location, uk):
    assert ("United Kingdom" in countries_in(location)) is uk
    if not uk:
        assert "Other" in countries_in(location)
