"""Scout tools: JobSpy search, dedupe, hard filters."""
from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any, Iterable

from .config import FilterPrefs, SearchPrefs
from .state import JobPosting

log = logging.getLogger(__name__)

SUPPORTED_SITES = {"linkedin", "indeed", "glassdoor", "google", "naukri", "zip_recruiter"}


def job_id(company: str, title: str, location: str) -> str:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
    key = f"{norm(company)}|{norm(title)}|{norm(location)}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _salary(row: dict) -> str | None:
    lo, hi, cur, per = (_clean(row.get(k)) for k in ("min_amount", "max_amount", "currency", "interval"))
    if lo is None and hi is None:
        return None
    rng = f"{lo:,.0f}" if lo else ""
    if hi:
        rng = f"{rng}–{hi:,.0f}" if rng else f"{hi:,.0f}"
    return " ".join(x for x in [cur or "", rng, f"/{per}" if per else ""] if x).strip()


def row_to_posting(row: dict) -> JobPosting | None:
    title = _clean(row.get("title")) or ""
    url = _clean(row.get("job_url")) or ""
    if not title or not url:
        return None
    company = _clean(row.get("company")) or ""
    location = _clean(row.get("location")) or ""
    date = _clean(row.get("date_posted"))
    return JobPosting(
        id=job_id(company, title, location),
        site=str(_clean(row.get("site")) or ""),
        title=str(title),
        company=str(company),
        location=str(location),
        url=str(url),
        url_direct=_clean(row.get("job_url_direct")),
        description=str(_clean(row.get("description")) or ""),
        date_posted=str(date) if date is not None else None,
        is_remote=bool(_clean(row.get("is_remote"))) if _clean(row.get("is_remote")) is not None else None,
        salary=_salary(row),
    )


def search_site(site: str, term: str, location: str, prefs: SearchPrefs) -> list[JobPosting]:
    """One JobSpy call. Failures are logged and return [] so one site can't break a run."""
    from jobspy import scrape_jobs

    kwargs: dict[str, Any] = dict(
        site_name=[site],
        search_term=term,
        location=location,
        results_wanted=prefs.results_per_site,
        hours_old=prefs.hours_old,
        country_indeed=prefs.country_indeed,
        verbose=0,
    )
    if site == "linkedin":
        kwargs["linkedin_fetch_description"] = True
    if site == "google":
        when = "since yesterday" if prefs.hours_old <= 24 else "in the last week"
        kwargs["google_search_term"] = f"{term} jobs near {location} {when}"
    if prefs.remote_only:
        kwargs["is_remote"] = True
    try:
        df = scrape_jobs(**kwargs)
    except Exception as e:  # noqa: BLE001
        log.warning("search failed site=%s term=%r loc=%r: %s", site, term, location, e)
        return []
    out = []
    for row in df.to_dict(orient="records"):
        p = row_to_posting(row)
        if p:
            p.site = p.site or site
            out.append(p)
    log.info("site=%s term=%r loc=%r -> %d jobs", site, term, location, len(out))
    return out


def search_all(prefs: SearchPrefs, titles: list[str]) -> list[JobPosting]:
    from .runlock import set_progress

    jobs: list[JobPosting] = []
    for site in prefs.sites:
        if site not in SUPPORTED_SITES:
            log.warning("unsupported site %r skipped", site)
            continue
        for term in titles:
            for loc in prefs.locations:
                set_progress(f"Searching {site}: {term} in {loc} ({len(jobs)} found so far)")
                jobs.extend(search_site(site, term, loc, prefs))
    return jobs


# ---------- dedupe + filters ----------

YEARS_RE = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years?|yrs?)", re.I
)


def required_years(text: str) -> tuple[float, float | None] | None:
    """Best-effort 'X-Y years' requirement from a description (first plausible match)."""
    for m in YEARS_RE.finditer(text[:6000]):
        lo = float(m.group(1))
        hi = float(m.group(2)) if m.group(2) else None
        if lo > 25 or (hi is not None and (hi > 30 or hi < lo)):
            continue
        return lo, hi
    return None


def dedupe(jobs: Iterable[JobPosting]) -> list[JobPosting]:
    seen: dict[str, JobPosting] = {}
    for j in jobs:
        prev = seen.get(j.id)
        # keep the copy with the longest description
        if prev is None or len(j.description) > len(prev.description):
            seen[j.id] = j
    return list(seen.values())


def filter_reason(job: JobPosting, f: FilterPrefs) -> str | None:
    """Return why a job fails the hard filters, or None if it passes."""
    company = job.company.lower()
    if any(c.lower() in company for c in f.exclude_companies if c):
        return "excluded company"
    hay = f"{job.title}\n{job.description}".lower()
    for kw in f.exclude_keywords:
        if kw and re.search(rf"\b{re.escape(kw.lower())}\b", hay):
            return f"excluded keyword: {kw}"
    if f.title_must_include_any and not any(k.lower() in job.title.lower() for k in f.title_must_include_any):
        return "title filter"
    req = required_years(job.description)
    if req:
        lo, hi = req
        if f.max_years is not None and lo > f.max_years:
            return f"requires {lo:g}+ years"
        if f.min_years is not None and hi is not None and hi < f.min_years:
            return f"requires at most {hi:g} years"
    return None
