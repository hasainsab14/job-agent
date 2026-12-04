"""Supervisor graph: profile → scout → matcher → writer → ⏸ human_review → applier."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from . import config, db, llm
from .agents import nodes
from .state import AgentState, Profile

log = logging.getLogger(__name__)


def build(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("profile", nodes.profile_agent)
    g.add_node("scout", nodes.scout_agent)
    g.add_node("matcher", nodes.matcher_agent)
    g.add_node("writer", nodes.writer_agent)
    g.add_node("human_review", nodes.human_review)
    g.add_node("applier", nodes.applier_agent)

    g.add_edge(START, "profile")
    g.add_edge("profile", "scout")
    g.add_conditional_edges("scout", lambda s: "matcher" if s.get("new_job_ids") and not s.get("dry_run") else END,
                            ["matcher", END])
    g.add_conditional_edges("matcher", lambda s: "writer" if s.get("match_ids") else END, ["writer", END])
    g.add_edge("writer", "human_review")
    g.add_conditional_edges("human_review", lambda s: "applier" if s.get("approved") else END, ["applier", END])
    g.add_edge("applier", END)
    return g.compile(checkpointer=checkpointer)


@contextmanager
def compiled() -> Iterator:
    from langgraph.checkpoint.sqlite import SqliteSaver

    conn = sqlite3.connect(str(config.data_dir() / "checkpoints.sqlite"), check_same_thread=False)
    try:
        yield build(SqliteSaver(conn))
    finally:
        conn.close()


def _cfg(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}}


def start_run(dry_run: bool = False) -> tuple[str, dict]:
    db.init_db()
    run_id = datetime.now().strftime("run-%Y%m%d-%H%M%S")
    with compiled() as g, llm.run_context(run_id):
        state = g.invoke({"run_id": run_id, "dry_run": dry_run, "errors": []}, _cfg(run_id))
    return run_id, state


def is_waiting(run_id: str) -> bool:
    with compiled() as g:
        return "human_review" in (g.get_state(_cfg(run_id)).next or ())


def resume_run(run_id: str, approved: list[str]) -> dict:
    with compiled() as g, llm.run_context(run_id):
        return g.invoke(Command(resume={"approved": approved}), _cfg(run_id))


def apply_approved() -> dict[str, str]:
    """Apply every approved job: resume paused runs, then apply leftovers directly."""
    from .apply import apply_jobs
    from .profile import get_profile

    approved = db.jobs_with_status("approved")
    by_run: dict[str | None, list[str]] = {}
    for j in approved:
        by_run.setdefault(j.run_id, []).append(j.id)

    out: dict[str, str] = {}
    leftovers: list[str] = []
    for run_id, ids in by_run.items():
        if run_id and is_waiting(run_id):
            # Jobs from this run still pending review will be applied later via the direct path.
            state = resume_run(run_id, ids)
            out.update({k: v["status"] for k, v in (state.get("apply_results") or {}).items()})
        else:
            leftovers.extend(ids)
    if leftovers:
        run_id = datetime.now().strftime("apply-%Y%m%d-%H%M%S")
        with llm.run_context(run_id):
            profile: Profile = get_profile()
            out.update({k: v.status for k, v in apply_jobs(leftovers, profile).items()})
    return out
