import math

from job_agent.config import FilterPrefs
from job_agent.search import dedupe, filter_reason, job_id, required_years, row_to_posting
from job_agent.state import JobPosting


def jp(**kw):
    base = dict(id="x", site="linkedin", title="Backend Engineer", company="Acme", url="https://x")
    base.update(kw)
    return JobPosting(**base)


def test_job_id_normalizes():
    assert job_id("Acme, Inc.", "Backend Engineer", "Bengaluru") == job_id("acme inc", "backend  engineer", "BENGALURU")
    assert job_id("Acme", "Backend Engineer", "Pune") != job_id("Acme", "Backend Engineer", "Bengaluru")


def test_row_to_posting_handles_nan():
    p = row_to_posting({"title": "Dev", "job_url": "https://j", "company": math.nan, "location": "Remote",
                        "description": math.nan, "is_remote": math.nan, "site": "indeed",
                        "min_amount": 10.0, "max_amount": 20.0, "currency": "INR", "interval": "yearly"})
    assert p.company == "" and p.description == "" and p.is_remote is None
    assert p.salary == "INR 10–20 /yearly"
    assert row_to_posting({"title": math.nan, "job_url": "https://j"}) is None


def test_dedupe_keeps_longest_description():
    out = dedupe([jp(id="a", description="short"), jp(id="a", description="much longer text"), jp(id="b")])
    assert len(out) == 2 and next(j for j in out if j.id == "a").description == "much longer text"


def test_required_years():
    assert required_years("We need 3-5 years of experience") == (3, 5)
    assert required_years("Minimum 7+ yrs in Python") == (7, None)
    assert required_years("no requirement here") is None


def test_filter_reason():
    f = FilterPrefs(min_years=3, max_years=8, exclude_companies=["BadCo"], exclude_keywords=["internship"],
                    title_must_include_any=[])
    assert filter_reason(jp(company="BadCo Ltd"), f) == "excluded company"
    assert filter_reason(jp(description="Summer internship"), f).startswith("excluded keyword")
    assert filter_reason(jp(description="Requires 10+ years"), f) == "requires 10+ years"
    assert filter_reason(jp(description="0-2 years experience"), f) == "requires at most 2 years"
    assert filter_reason(jp(description="4-6 years experience"), f) is None
    f.title_must_include_any = ["python"]
    assert filter_reason(jp(), f) == "title filter"
