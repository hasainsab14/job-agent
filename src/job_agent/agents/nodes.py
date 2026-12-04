"""The five agents as LangGraph nodes. Each reads/writes the DB and returns IDs into state."""
from __future__ import annotations

import logging

from .. import config, db
from ..llm import BudgetExceeded, LLMError
from ..runlock import set_progress
from ..state import AgentState, JobPosting, Profile

log = logging.getLogger(__name__)


def _posting(job: db.Job) -> JobPosting:
    return JobPosting(**{k: getattr(job, k) for k in JobPosting.model_fields})


# 1. Profile Agent ---------------------------------------------------------------
def profile_agent(state: AgentState) -> dict:
    from ..profile import get_profile

    if state.get("dry_run"):
        return {"profile": {}}
    set_progress("Reading your resume")
    profile = get_profile()
    db.log_node(state["run_id"], "profile", skills=len(profile.skills), years=profile.total_years)
    return {"profile": profile.model_dump()}


# 2. Scout Agent -----------------------------------------------------------------
def scout_agent(state: AgentState) -> dict:
    from ..search import dedupe, filter_reason, search_all

    s = config.load_settings()
    titles = s.search.titles or Profile.model_validate(state.get("profile") or {}).titles[:3]
    if not titles:
        raise ValueError("No search titles: set search.titles in preferences.yaml")
    raw = search_all(s.search, titles)
    jobs = dedupe(raw)
    known = db.existing_ids([j.id for j in jobs])
    new_ids, filtered = [], 0
    if state.get("dry_run"):  # preview only: don't mark jobs as seen, so a real run still scores them
        new_ids = [j.id for j in jobs if j.id not in known and not filter_reason(j, s.filters)]
        for j in jobs[:15]:
            log.info("  [%s] %s — %s (%s)", j.site, j.title, j.company, j.location)
        db.log_node(state["run_id"], "scout", raw=len(raw), unique=len(jobs), new=len(new_ids), dry_run=True)
        return {"new_job_ids": new_ids}
    with db.session() as sess:
        for j in jobs:
            if j.id in known:
                continue
            reason = filter_reason(j, s.filters)
            row = db.Job(**j.model_dump(), run_id=state["run_id"])
            if reason:
                row.status, row.note = "archived", reason
                filtered += 1
            else:
                new_ids.append(j.id)
            sess.add(row)
        sess.commit()
    # Retry earlier jobs that were never scored (LLM error, budget hit, interrupted run).
    retry = [j.id for j in db.jobs_with_status("new") if j.score is None and j.id not in new_ids]
    db.log_node(state["run_id"], "scout", raw=len(raw), unique=len(jobs), already_seen=len(known),
                filtered=filtered, new=len(new_ids), retry=len(retry))
    log.info("scout: %d raw, %d unique, %d new after filters, %d unscored retried",
             len(raw), len(jobs), len(new_ids), len(retry))
    return {"new_job_ids": new_ids + retry}


# 3. Matcher Agent ---------------------------------------------------------------
def matcher_agent(state: AgentState) -> dict:
    from ..matching import prefilter, score_job

    s = config.load_settings().match
    profile = Profile.model_validate(state["profile"])
    jobs = [_posting(j) for j in db.jobs_by_ids(state.get("new_job_ids", []))]
    ranked = prefilter(profile, jobs, s.prefilter_top_k)
    keep = {j.id for j, _ in ranked}
    for j in jobs:
        if j.id not in keep:
            db.update_job(j.id, status="archived", note="below pre-filter cut")

    match_ids, errors = [], list(state.get("errors", []))
    for n, (job, sim) in enumerate(ranked, 1):
        set_progress(f"Scoring job {n} of {len(ranked)} ({len(match_ids)} matches so far): {job.title} @ {job.company}")
        try:
            m = score_job(profile, job, s.description_max_chars)
        except BudgetExceeded as e:
            errors.append(str(e))
            db.update_job(job.id, prefilter=sim, note="not scored: budget")
            continue
        except LLMError as e:
            errors.append(f"score {job.id}: {e}")
            db.update_job(job.id, prefilter=sim, note="score failed")
            continue
        passed = m.score >= s.threshold
        db.update_job(job.id, prefilter=sim, score=m.score, match=m.model_dump(),
                      status="new" if passed else "archived", note=None if passed else "below threshold")
        if passed:
            match_ids.append(job.id)
    db.log_node(state["run_id"], "matcher", scored=len(ranked), matched=len(match_ids))
    return {"match_ids": match_ids, "errors": errors}


# 4. Writer Agent ----------------------------------------------------------------
def writer_agent(state: AgentState) -> dict:
    from ..tailor import ungrounded_claims, write_draft

    s = config.load_settings().match
    profile = Profile.model_validate(state["profile"])
    draft_ids, errors = [], list(state.get("errors", []))
    todo = db.jobs_by_ids(state.get("match_ids", []))
    for n, job in enumerate(todo, 1):
        set_progress(f"Writing cover letter {n} of {len(todo)}: {job.title} @ {job.company}")
        try:
            d = write_draft(profile, _posting(job), s.description_max_chars)
        except (LLMError, BudgetExceeded) as e:
            errors.append(f"draft {job.id}: {e}")
            d = None
        fields: dict = {"status": "pending_review"}
        if d:
            fields.update(cover_letter=d.cover_letter, answers=d.screening_answers,
                          ungrounded=ungrounded_claims(d, profile))
        else:
            fields["note"] = "draft failed; write your own or retry"
        db.update_job(job.id, **fields)
        draft_ids.append(job.id)
    db.log_node(state["run_id"], "writer", drafted=len(draft_ids))
    return {"draft_ids": draft_ids, "errors": errors}


# Human review (interrupt) ---------------------------------------------------------
def human_review(state: AgentState) -> dict:
    from langgraph.types import interrupt

    pending = state.get("draft_ids", [])
    if not pending:
        return {"approved": []}
    decision = interrupt({"run_id": state["run_id"], "pending": pending})
    approved = [i for i in (decision or {}).get("approved", []) if i in pending]
    return {"approved": approved}


# 5. Applier Agent ---------------------------------------------------------------
def applier_agent(state: AgentState) -> dict:
    from ..apply import apply_jobs

    profile = Profile.model_validate(state["profile"])
    results = apply_jobs(state.get("approved", []), profile)
    db.log_node(state["run_id"], "applier", **{k: v.status for k, v in results.items()})
    return {"apply_results": {k: v.model_dump() for k, v in results.items()}}
