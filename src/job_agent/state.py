"""Domain models and the LangGraph state.

The graph state holds only IDs and small dicts; SQLite (db.py) is the source of
truth for job data, so checkpoints stay small and serializable.
"""
from __future__ import annotations

import re
from typing import Any, TypedDict

from pydantic import BaseModel, Field, field_validator


class Experience(BaseModel):
    company: str = ""
    title: str = ""
    start: str | None = None
    end: str | None = None
    highlights: list[str] = Field(default_factory=list)


class Profile(BaseModel):
    name: str = ""
    headline: str = ""
    summary: str = ""
    total_years: float = 0
    skills: list[str] = Field(default_factory=list)
    titles: list[str] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)

    @field_validator("total_years", mode="before")
    @classmethod
    def _years(cls, v: Any) -> float:
        if v in (None, ""):
            return 0
        if isinstance(v, str):
            m = re.search(r"\d+(\.\d+)?", v)
            return float(m.group()) if m else 0
        return v

    def compact(self) -> str:
        """Short text used in prompts (~400-600 tokens)."""
        lines = [
            f"{self.name} — {self.headline}".strip(" —"),
            f"Total experience: {self.total_years:g} years",
            f"Skills: {', '.join(self.skills[:40])}",
        ]
        if self.titles:
            lines.append(f"Titles: {', '.join(self.titles[:6])}")
        if self.summary:
            lines.append(f"Summary: {self.summary[:400]}")
        for e in self.experience[:4]:
            when = f" ({e.start or '?'}–{e.end or 'present'})" if (e.start or e.end) else ""
            lines.append(f"- {e.title} @ {e.company}{when}")
            for h in e.highlights[:2]:
                lines.append(f"    • {h[:180]}")
        if self.education:
            lines.append(f"Education: {'; '.join(self.education[:3])}")
        if self.certifications:
            lines.append(f"Certifications: {'; '.join(self.certifications[:5])}")
        return "\n".join(lines)

    def corpus(self) -> str:
        """Everything known about the candidate, lowercased, for grounding checks."""
        return self.model_dump_json().lower()


class JobPosting(BaseModel):
    id: str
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


class MatchResult(BaseModel):
    score: int = 0
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)

    @field_validator("score", mode="before")
    @classmethod
    def _clamp(cls, v: Any) -> int:
        try:
            return max(0, min(100, int(float(v))))
        except (TypeError, ValueError):
            return 0


class Draft(BaseModel):
    cover_letter: str = ""
    screening_answers: dict[str, str] = Field(default_factory=dict)
    claims_used: list[str] = Field(default_factory=list)


class ApplyResult(BaseModel):
    job_id: str
    status: str
    note: str = ""


class AgentState(TypedDict, total=False):
    run_id: str
    dry_run: bool
    profile: dict
    new_job_ids: list[str]
    match_ids: list[str]
    draft_ids: list[str]
    approved: list[str]
    apply_results: dict[str, dict]
    errors: list[str]
