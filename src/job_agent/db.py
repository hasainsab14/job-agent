"""SQLite storage: jobs, LLM token usage, node logs, questions for the human."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import func
from sqlmodel import JSON, Column, Field, Session, SQLModel, create_engine, select

from . import config


def now() -> datetime:
    return datetime.now(timezone.utc)


STATUSES = (
    "new",              # found, not yet scored or scored but not drafted
    "archived",         # filtered out / below threshold
    "pending_review",   # drafted, waiting for you
    "approved",         # you approved; waiting for the applier
    "skipped",          # you skipped
    "applying",         # browser is filling the form
    "ready_to_submit",  # form filled, waiting for you to click Submit
    "applied",
    "needs_manual",     # agent could not finish; do it yourself
    "error",
    "interview",
    "rejected",
    "offer",
)

TRANSITIONS: dict[str, set[str]] = {
    "new": {"archived", "pending_review"},
    "archived": {"pending_review"},
    "pending_review": {"approved", "skipped"},
    "approved": {"applying", "skipped", "pending_review"},
    "skipped": {"pending_review", "approved"},
    "applying": {"ready_to_submit", "needs_manual", "error", "applied", "approved"},
    "ready_to_submit": {"applied", "needs_manual"},
    "needs_manual": {"applied", "approved", "skipped"},
    "error": {"approved", "skipped", "needs_manual"},
    "applied": {"interview", "rejected"},
    "interview": {"rejected", "offer"},
    "rejected": set(),
    "offer": set(),
}


class InvalidTransition(ValueError):
    pass


class Job(SQLModel, table=True):
    id: str = Field(primary_key=True)
    run_id: str | None = Field(default=None, index=True)
    site: str
    title: str
    company: str = ""
    location: str = ""
    url: str
    url_direct: str | None = None
    description: str = ""
    date_posted: str | None = None
    is_remote: bool | None = None
    salary: str | None = None
    status: str = Field(default="new", index=True)
    prefilter: float | None = None
    score: int | None = None
    match: dict | None = Field(default=None, sa_column=Column(JSON))
    cover_letter: str | None = None
    answers: dict | None = Field(default=None, sa_column=Column(JSON))
    ungrounded: list | None = Field(default=None, sa_column=Column(JSON))
    note: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class LLMCall(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    run_id: str | None = Field(default=None, index=True)
    node: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    created_at: datetime = Field(default_factory=now, index=True)


class RunLog(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    run_id: str = Field(index=True)
    node: str
    info: dict | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class Question(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_id: str | None = None
    text: str
    answer: str | None = None
    created_at: datetime = Field(default_factory=now)


_engines: dict[str, Any] = {}


def engine():
    path = str(config.data_dir() / "jobs.sqlite")
    if path not in _engines:
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(eng)
        _engines[path] = eng
    return _engines[path]


def init_db() -> None:
    engine()


@contextmanager
def session() -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as s:
        yield s


# ---------- helpers ----------

def existing_ids(ids: list[str]) -> set[str]:
    if not ids:
        return set()
    with session() as s:
        return set(s.exec(select(Job.id).where(Job.id.in_(ids))).all())


def get_job(job_id: str) -> Job | None:
    with session() as s:
        return s.get(Job, job_id)


def jobs_by_ids(ids: list[str]) -> list[Job]:
    if not ids:
        return []
    with session() as s:
        rows = s.exec(select(Job).where(Job.id.in_(ids))).all()
    order = {i: n for n, i in enumerate(ids)}
    return sorted(rows, key=lambda j: order.get(j.id, 0))


def jobs_with_status(*statuses: str) -> list[Job]:
    with session() as s:
        q = select(Job).where(Job.status.in_(statuses)).order_by(Job.score.desc(), Job.created_at.desc())
        return list(s.exec(q).all())


def update_job(job_id: str, **fields: Any) -> Job:
    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise KeyError(job_id)
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = now()
        s.add(job)
        s.commit()
        return job


def set_status(job_id: str, status: str, note: str | None = None, force: bool = False) -> Job:
    if status not in STATUSES:
        raise InvalidTransition(f"unknown status {status!r}")
    job = get_job(job_id)
    if job is None:
        raise KeyError(job_id)
    if not force and status != job.status and status not in TRANSITIONS.get(job.status, set()):
        raise InvalidTransition(f"{job.status} -> {status} not allowed for {job_id}")
    fields: dict[str, Any] = {"status": status}
    if note is not None:
        fields["note"] = note
    return update_job(job_id, **fields)


def record_llm_call(run_id: str | None, node: str, model: str, tokens_in: int, tokens_out: int) -> None:
    with session() as s:
        s.add(LLMCall(run_id=run_id, node=node, model=model, tokens_in=tokens_in, tokens_out=tokens_out))
        s.commit()


def log_node(run_id: str, node: str, **info: Any) -> None:
    with session() as s:
        s.add(RunLog(run_id=run_id, node=node, info=info))
        s.commit()


def tokens_since(since: datetime) -> dict[str, int]:
    """Total tokens per model since a time."""
    with session() as s:
        rows = s.exec(
            select(LLMCall.model, func.sum(LLMCall.tokens_in), func.sum(LLMCall.tokens_out))
            .where(LLMCall.created_at >= since)
            .group_by(LLMCall.model)
        ).all()
    return {m: int(i or 0) + int(o or 0) for m, i, o in rows}


def count_site_applications_since(site: str, since: datetime) -> int:
    with session() as s:
        return s.exec(
            select(func.count()).select_from(Job).where(
                Job.site == site,
                Job.status.in_(("ready_to_submit", "applied", "applying")),
                Job.updated_at >= since,
            )
        ).one()


def ask_question(job_id: str | None, text: str) -> int:
    with session() as s:
        q = Question(job_id=job_id, text=text)
        s.add(q)
        s.commit()
        return q.id  # type: ignore[return-value]


def get_question(qid: int) -> Question | None:
    with session() as s:
        return s.get(Question, qid)


def open_questions() -> list[Question]:
    with session() as s:
        return list(s.exec(select(Question).where(Question.answer.is_(None)).order_by(Question.created_at)).all())


def answer_question(qid: int, answer: str) -> None:
    with session() as s:
        q = s.get(Question, qid)
        if q:
            q.answer = answer
            s.add(q)
            s.commit()


def all_jobs() -> list[Job]:
    with session() as s:
        return list(s.exec(select(Job)).all())
