"""Matcher tools: free local pre-filter (embeddings or TF-IDF) + LLM rubric score."""
from __future__ import annotations

import logging
import math
import os
import re
from collections import Counter

from .llm import llm_json, prompt
from .state import JobPosting, MatchResult, Profile

log = logging.getLogger(__name__)

STOP = set("""a an and are as at be by for from has have in is it of on or our the to we with you your will
this that their they them us job role team work working experience years year strong ability skills
knowledge required preferred plus etc using including must should can who what which about across""".split())


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z][a-z0-9+#.\-]{1,}", text.lower()) if t not in STOP]


def tfidf_similarity(query: str, docs: list[str]) -> list[float]:
    toks = [Counter(tokens(d)) for d in docs]
    q = Counter(tokens(query))
    n = len(docs) + 1
    df: Counter = Counter()
    for t in toks + [q]:
        df.update(t.keys())
    idf = {w: math.log((n + 1) / (c + 1)) + 1 for w, c in df.items()}

    def vec(c: Counter) -> dict[str, float]:
        v = {w: (1 + math.log(f)) * idf[w] for w, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    qv = vec(q)
    return [sum(qv.get(w, 0) * x for w, x in vec(t).items()) for t in toks]


def _embed_similarity(query: str, docs: list[str]) -> list[float] | None:
    if os.environ.get("JOB_AGENT_PREFILTER", "auto") == "tfidf":
        return None
    try:
        from sentence_transformers import SentenceTransformer, util
    except ImportError:
        return None
    model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    q = model.encode([query], normalize_embeddings=True)
    d = model.encode(docs, normalize_embeddings=True, batch_size=32)
    return util.cos_sim(q, d)[0].tolist()


def job_text(job: JobPosting, max_chars: int = 4000) -> str:
    return f"{job.title}\n{job.company} · {job.location}\n{job.description[:max_chars]}"


def prefilter(profile: Profile, jobs: list[JobPosting], top_k: int) -> list[tuple[JobPosting, float]]:
    if not jobs:
        return []
    query = profile.compact()
    docs = [job_text(j, 2000) for j in jobs]
    sims = _embed_similarity(query, docs) or tfidf_similarity(query, docs)
    ranked = sorted(zip(jobs, sims), key=lambda x: x[1], reverse=True)
    return ranked[:top_k]


def score_job(profile: Profile, job: JobPosting, max_chars: int) -> MatchResult:
    user = (
        f"CANDIDATE:\n{profile.compact()}\n\n"
        f"JOB: {job.title} at {job.company} ({job.location or 'location n/a'})"
        f"{' · remote' if job.is_remote else ''}{f' · salary {job.salary}' if job.salary else ''}\n"
        f"{job.description[:max_chars] or '(no description available)'}"
    )
    return llm_json(prompt("match_score"), user, MatchResult, role="score", node="matcher")
