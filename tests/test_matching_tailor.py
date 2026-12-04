from job_agent.matching import prefilter, score_job
from job_agent.state import Draft, JobPosting
from job_agent.tailor import ungrounded_claims


def jp(i, title, desc):
    return JobPosting(id=i, site="linkedin", title=title, company="C", url="https://x", description=desc)


def test_prefilter_ranks_relevant_first(profile):
    jobs = [
        jp("a", "Chef", "Cook pasta and manage the kitchen"),
        jp("b", "Backend Engineer", "Python Django PostgreSQL AWS Kafka microservices"),
        jp("c", "Accountant", "Tally GST bookkeeping"),
    ]
    ranked = prefilter(profile, jobs, top_k=2)
    assert [j.id for j, _ in ranked][0] == "b"
    assert len(ranked) == 2


def test_score_job_parses_and_clamps(profile, fake_llm):
    responses, calls = fake_llm
    responses["matcher"] = '```json\n{"score": 140, "matched_skills": ["Python"], "reasons": ["good"]}\n```'
    m = score_job(profile, jp("b", "Backend Engineer", "Python"), 1000)
    assert m.score == 100 and m.matched_skills == ["Python"] and calls == ["matcher"]


def test_score_job_repairs_bad_json(profile, fake_llm):
    responses, calls = fake_llm
    seq = iter(["not json at all", '{"score": 72}'])
    responses["matcher"] = lambda _: next(seq)
    assert score_job(profile, jp("b", "x", "y"), 100).score == 72
    assert len(calls) == 2


def test_ungrounded_claims(profile):
    d = Draft(cover_letter="...", claims_used=[
        "6 years of Python", "Led migration to AWS at Acme", "Built Kubernetes operators in Rust",
    ])
    assert ungrounded_claims(d, profile) == ["Built Kubernetes operators in Rust"]


def test_rate_limit_waits_then_succeeds(monkeypatch):
    import litellm

    from job_agent import llm
    sleeps, n = [], {"calls": 0}

    def fake_completion(model, **kw):
        n["calls"] += 1
        if n["calls"] == 1:
            raise litellm.RateLimitError("Rate limit reached. Please try again in 2.55s.", llm_provider="groq", model=model)
        return "ok"
    monkeypatch.setattr(litellm, "completion", fake_completion)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    assert llm._with_rate_limit_wait(litellm, "groq/x", {}) == "ok"
    assert sleeps == [3.05]


def test_daily_limit_does_not_sleep(monkeypatch):
    import litellm
    import pytest

    from job_agent import llm

    def fake_completion(model, **kw):
        raise litellm.RateLimitError("tokens per day (TPD). Please try again in 21m3.2s.", llm_provider="groq", model=model)
    monkeypatch.setattr(litellm, "completion", fake_completion)
    monkeypatch.setattr(llm.time, "sleep", lambda s: pytest.fail("should not sleep"))
    with pytest.raises(litellm.RateLimitError):
        llm._with_rate_limit_wait(litellm, "groq/x", {})
