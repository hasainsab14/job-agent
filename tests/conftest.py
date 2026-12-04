import json

import pytest

from job_agent import db


@pytest.fixture(autouse=True)
def tmp_home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_AGENT_HOME", str(tmp_path))
    monkeypatch.setenv("JOB_AGENT_PREFILTER", "tfidf")
    db._engines.clear()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "answers.yaml").write_text(
        "contact:\n  first_name: Asha\n  last_name: Rao\n  email: asha@example.com\n  phone: '9999999999'\n  city: Bengaluru\n"
        "links:\n  linkedin: https://linkedin.com/in/asha\n  github: ''\n  portfolio: ''\n"
        "work:\n  total_experience_years: '6'\n  notice_period_days: '30'\n  expected_ctc: '30 LPA'\n"
        "  work_authorization: 'Yes'\n  require_sponsorship: 'No'\n  willing_to_relocate: 'Yes'\n  open_to_remote: 'Yes'\n"
        "custom:\n  Are you comfortable working night shifts?: 'No'\n"
    )
    (tmp_path / "data" / "preferences.yaml").write_text(
        "search:\n  titles: [Backend Engineer]\n  locations: [Bengaluru]\n  sites: [linkedin]\n"
        "filters:\n  min_years: 3\n  max_years: 8\n  exclude_companies: [BadCo]\n  exclude_keywords: [internship]\n"
        "match:\n  threshold: 70\n  prefilter_top_k: 5\n"
        "models:\n  fallback: null\n"
    )
    yield tmp_path


@pytest.fixture
def profile():
    from job_agent.state import Profile
    return Profile(
        name="Asha Rao", headline="Backend engineer", total_years=6,
        skills=["Python", "Django", "PostgreSQL", "AWS", "Kafka"],
        titles=["Backend Engineer"],
        experience=[{"company": "Acme", "title": "Senior Engineer", "highlights": ["Led migration to AWS"]}],
    )


@pytest.fixture
def fake_llm(monkeypatch):
    """Patch llm.complete; responses keyed by node name."""
    from job_agent import llm

    responses = {}
    calls = []

    def fake(messages, role="write", json_mode=False, node="", temperature=0.2):
        calls.append(node)
        r = responses[node]
        out = r(messages) if callable(r) else r
        db.record_llm_call(llm.current_run_id(), node, f"fake-{role}", 100, 20)
        return out if isinstance(out, str) else json.dumps(out)

    monkeypatch.setattr(llm, "complete", fake)
    return responses, calls
