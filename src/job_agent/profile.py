"""Resume PDF -> structured Profile (one LLM call, cached by resume hash)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import config
from .llm import llm_json, prompt
from .state import Profile


def read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages).strip()


def _cache_path() -> Path:
    return config.data_dir() / "profile.json"


def get_profile(force: bool = False) -> Profile:
    settings = config.load_settings()
    resume = settings.resume_file()
    if not resume.exists():
        raise FileNotFoundError(f"Resume not found at {resume}. Put your PDF there or set resume_path in preferences.yaml.")
    digest = hashlib.sha256(resume.read_bytes()).hexdigest()

    cache = _cache_path()
    if cache.exists() and not force:
        data = json.loads(cache.read_text())
        if data.get("_hash") == digest:
            data.pop("_hash", None)
            return Profile.model_validate(data)

    text = read_pdf(resume)
    if len(text) < 200:
        raise ValueError("Could not extract text from the resume PDF (is it a scanned image?). Export a text-based PDF.")
    profile = llm_json(prompt("profile_extract"), f"RESUME:\n{text[:15000]}", Profile, role="write", node="profile")
    cache.write_text(json.dumps({**profile.model_dump(), "_hash": digest}, indent=2))
    return profile
