"""Paths, settings (preferences.yaml) and standard answers (answers.yaml)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

PACKAGE_DIR = Path(__file__).resolve().parent
PROMPTS_DIR = PACKAGE_DIR / "prompts"


def home() -> Path:
    """Project root (holds data/, .env). Override with JOB_AGENT_HOME."""
    env = os.environ.get("JOB_AGENT_HOME")
    return Path(env).resolve() if env else PACKAGE_DIR.parents[1]


def data_dir() -> Path:
    d = home() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def prefs_path() -> Path:
    return data_dir() / "preferences.yaml"


def answers_path() -> Path:
    return data_dir() / "answers.yaml"


load_dotenv(home() / ".env")


class SearchPrefs(BaseModel):
    titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=lambda: ["Remote"])
    sites: list[str] = Field(default_factory=lambda: ["linkedin", "indeed", "glassdoor", "google", "naukri"])
    country_indeed: str = "India"
    hours_old: int = 24
    results_per_site: int = 25
    remote_only: bool = False


class FilterPrefs(BaseModel):
    min_years: float | None = None
    max_years: float | None = None
    exclude_companies: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    title_must_include_any: list[str] = Field(default_factory=list)


class MatchPrefs(BaseModel):
    threshold: int = 75
    prefilter_top_k: int = 40
    description_max_chars: int = 4000
    max_llm_calls_per_run: int = 120


class ApplyPrefs(BaseModel):
    daily_cap_per_site: int = 20
    min_delay_s: float = 3
    max_delay_s: float = 9
    max_react_steps: int = 15
    submit_wait_minutes: float = 15
    question_wait_seconds: float = 300


class ModelPrefs(BaseModel):
    score: str = "groq/openai/gpt-oss-20b"
    write: str = "groq/openai/gpt-oss-120b"
    fallback: str | None = "ollama/llama3.2"


class Settings(BaseModel):
    resume_path: str = "data/resume.pdf"
    search: SearchPrefs = Field(default_factory=SearchPrefs)
    filters: FilterPrefs = Field(default_factory=FilterPrefs)
    match: MatchPrefs = Field(default_factory=MatchPrefs)
    apply: ApplyPrefs = Field(default_factory=ApplyPrefs)
    models: ModelPrefs = Field(default_factory=ModelPrefs)

    def resume_file(self) -> Path:
        p = Path(self.resume_path)
        return p if p.is_absolute() else home() / p


def load_settings(path: Path | None = None) -> Settings:
    path = path or prefs_path()
    if not path.exists():
        return Settings()
    raw = yaml.safe_load(path.read_text()) or {}
    return Settings.model_validate(raw)


def load_answers() -> dict[str, Any]:
    p = answers_path()
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text()) or {}


def save_custom_answer(question: str, answer: str) -> None:
    data = load_answers()
    data.setdefault("custom", {})
    data["custom"] = data["custom"] or {}
    data["custom"][question.strip()] = answer
    answers_path().write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def init_files() -> list[str]:
    """Copy example config files into data/ if missing. Returns created paths."""
    created = []
    root = home()
    for src, dst in [
        (root / "preferences.example.yaml", prefs_path()),
        (root / "answers.example.yaml", answers_path()),
        (root / ".env.example", root / ".env"),
    ]:
        if src.exists() and not dst.exists():
            shutil.copy(src, dst)
            created.append(str(dst))
    return created
