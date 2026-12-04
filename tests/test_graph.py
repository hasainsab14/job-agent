"""End-to-end graph run with fake search, LLM and applier: interrupt, then resume."""
from job_agent import db, graph
from job_agent.state import ApplyResult, JobPosting


def jp(title, company, desc):
    from job_agent.search import job_id
    return JobPosting(id=job_id(company, title, "Bengaluru"), site="linkedin", title=title, company=company,
                      location="Bengaluru", url=f"https://x/{company}", description=desc)


GOOD = jp("Backend Engineer", "Acme", "Python Django PostgreSQL AWS Kafka. 4-6 years.")
OK = jp("Python Developer", "Beta", "Python AWS APIs. 3-5 years.")
BAD_CO = jp("Backend Engineer", "BadCo", "Python")
SENIOR = jp("Principal Engineer", "Gamma", "Python. 12+ years required.")


def setup(monkeypatch, profile, fake_llm):
    import job_agent.apply as apply_mod
    import job_agent.profile as profile_mod
    import job_agent.search as search_mod

    monkeypatch.setattr(search_mod, "search_all", lambda prefs, titles: [GOOD, OK, BAD_CO, SENIOR, GOOD])
    monkeypatch.setattr(profile_mod, "get_profile", lambda force=False: profile)
    applied = []

    def fake_apply(ids, prof):
        applied.extend(ids)
        out = {}
        for i in ids:
            db.set_status(i, "applying")
            db.set_status(i, "applied", force=True)
            out[i] = ApplyResult(job_id=i, status="applied")
        return out

    monkeypatch.setattr(apply_mod, "apply_jobs", fake_apply)
    responses, calls = fake_llm
    responses["matcher"] = lambda msgs: {"score": 90 if "at Acme (" in msgs[1]["content"] else 50, "reasons": ["r"]}
    responses["writer"] = {"cover_letter": "Dear Hiring Team, ...", "screening_answers": {"Why?": "Because"},
                           "claims_used": ["6 years of Python", "Rust compiler author"]}
    return applied, calls


def test_full_run_interrupt_and_resume(monkeypatch, profile, fake_llm):
    applied, calls = setup(monkeypatch, profile, fake_llm)
    run_id, state = graph.start_run()

    assert sorted(state["new_job_ids"]) == sorted([GOOD.id, OK.id])  # deduped + hard-filtered
    assert state["match_ids"] == [GOOD.id]
    assert state["draft_ids"] == [GOOD.id]
    assert graph.is_waiting(run_id)
    job = db.get_job(GOOD.id)
    assert job.status == "pending_review" and job.score == 90
    assert job.ungrounded == ["Rust compiler author"]
    assert db.get_job(OK.id).status == "archived" and db.get_job(BAD_CO.id).note == "excluded company"
    assert db.get_job(SENIOR.id).note == "requires 12+ years"
    assert calls.count("matcher") == 2 and calls.count("writer") == 1

    # second run sees the same jobs again -> nothing new, ends early, no LLM calls
    _, state2 = graph.start_run()
    assert state2["new_job_ids"] == [] and calls.count("matcher") == 2

    # approve in "dashboard", then apply resumes the paused run
    db.set_status(GOOD.id, "approved")
    assert graph.apply_approved() == {GOOD.id: "applied"}
    assert applied == [GOOD.id] and not graph.is_waiting(run_id)
    assert db.get_job(GOOD.id).status == "applied"


def test_dry_run_uses_no_llm(monkeypatch, profile, fake_llm):
    _, calls = setup(monkeypatch, profile, fake_llm)
    _, state = graph.start_run(dry_run=True)
    assert len(state["new_job_ids"]) == 2 and calls == []
    assert "match_ids" not in state


def test_budget_stops_scoring(monkeypatch, profile, fake_llm):
    setup(monkeypatch, profile, fake_llm)
    from job_agent import llm
    real_ctx = llm.run_context
    monkeypatch.setattr(graph.llm, "run_context", lambda run_id, max_calls=None: real_ctx(run_id, 0))
    _, state = graph.start_run()
    assert state.get("match_ids") == [] and any("budget" in e for e in state["errors"])


def test_failed_scores_are_retried_next_run(monkeypatch, profile, fake_llm):
    _, calls = setup(monkeypatch, profile, fake_llm)
    responses, _ = fake_llm
    from job_agent import llm

    def boom(_):
        raise llm.LLMError("temporary")
    responses["matcher"] = boom
    _, state = graph.start_run()
    assert state["match_ids"] == [] and db.get_job(GOOD.id).status == "new" and db.get_job(GOOD.id).score is None

    responses["matcher"] = lambda msgs: {"score": 90 if "at Acme (" in msgs[1]["content"] else 50}
    _, state2 = graph.start_run()
    assert state2["match_ids"] == [GOOD.id]


def test_config_error_stops_run(monkeypatch, profile, fake_llm):
    setup(monkeypatch, profile, fake_llm)
    responses, calls = fake_llm
    from job_agent import llm

    def bad(_):
        raise llm.ConfigError("model not found")
    responses["matcher"] = bad
    import pytest
    with pytest.raises(llm.ConfigError):
        graph.start_run()
    assert calls.count("matcher") == 1  # stopped at the first job, not once per job
