"""Writer tools: cover letter + screening answers, and a grounding check against the profile."""
from __future__ import annotations

from .llm import llm_json, prompt
from .matching import tokens
from .state import Draft, JobPosting, Profile

# Words that carry no factual weight in a claim.
FILLER = set("""led built worked work used using years year experience experienced strong deep hands-on
developed designed delivered including across multiple various team teams company role roles""".split())


def write_draft(profile: Profile, job: JobPosting, max_chars: int = 4000) -> Draft:
    user = (
        f"CANDIDATE:\n{profile.compact()}\n\n"
        f"JOB: {job.title} at {job.company} ({job.location})\n{job.description[:max_chars]}"
    )
    return llm_json(prompt("cover_letter"), user, Draft, role="write", node="writer")


def ungrounded_claims(draft: Draft, profile: Profile, min_overlap: float = 0.6) -> list[str]:
    """Claims whose significant words mostly don't appear anywhere in the profile."""
    corpus = profile.corpus()
    bad = []
    for claim in draft.claims_used:
        words = [w for w in tokens(claim) if w not in FILLER and len(w) > 2 and not w.isdigit()]
        if not words:
            continue
        hit = sum(1 for w in words if w in corpus)
        if hit / len(words) < min_overlap:
            bad.append(claim)
    return bad
