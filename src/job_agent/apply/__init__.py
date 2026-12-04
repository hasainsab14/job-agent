"""Applier runner: one browser, jobs one at a time, waits for YOUR Submit click on each."""
from __future__ import annotations

import logging
import re
import time
from datetime import timedelta

from .. import config, db
from ..state import ApplyResult, JobPosting, Profile

log = logging.getLogger(__name__)

CONFIRM_RE = re.compile(
    r"application (was |has been )?(sent|submitted|received)|thank(s| you) for (applying|your application)"
    r"|successfully applied|you applied",
    re.I,
)
CONFIRM_URL_RE = re.compile(r"thank|confirm|success|submitted", re.I)


def _posting(job: db.Job) -> JobPosting:
    return JobPosting(**{k: getattr(job, k) for k in JobPosting.model_fields})


def _flow(site: str, job: db.Job):
    from . import generic, linkedin, naukri

    if site == "linkedin":
        return linkedin.apply
    if site == "naukri":
        return naukri.apply
    return generic.apply


def wait_for_submission(ctx_browser, start_pages: int, minutes: float) -> tuple[str, str]:
    """Poll open tabs for a confirmation until you submit, close the tabs, or time out."""
    from .forms import page_text

    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        pages = [p for p in ctx_browser.pages[start_pages:] if not p.is_closed()]
        if not pages:
            return "needs_manual", "Tab closed before a confirmation was seen. Mark it Applied in the dashboard if you submitted."
        for p in pages:
            try:
                if CONFIRM_URL_RE.search(p.url) or CONFIRM_RE.search(page_text(p, 8000)):
                    return "applied", "confirmation detected"
            except Exception:  # noqa: BLE001
                continue
        time.sleep(2)
    return "needs_manual", f"No confirmation within {minutes:g} min"


def _over_cap(site: str) -> bool:
    cap = config.load_settings().apply.daily_cap_per_site
    return db.count_site_applications_since(site, db.now() - timedelta(hours=24)) >= cap


def apply_jobs(job_ids: list[str], profile: Profile) -> dict[str, ApplyResult]:
    from . import forms
    from .browser import human_delay, open_context

    settings = config.load_settings()
    results: dict[str, ApplyResult] = {}
    jobs = [j for j in db.jobs_by_ids(job_ids) if j.status == "approved"]
    if not jobs:
        return results
    if not settings.resume_file().exists():
        raise FileNotFoundError(f"Resume missing at {settings.resume_file()}")

    with open_context() as browser:
        for job in jobs:
            if _over_cap(job.site):
                results[job.id] = ApplyResult(job_id=job.id, status="approved", note="daily cap reached; will retry tomorrow")
                continue
            from ..runlock import set_progress
            set_progress(f"Filling application: {job.title} @ {job.company}")
            db.set_status(job.id, "applying")
            start = len(browser.pages)
            page = browser.new_page()
            ctx = forms.make_context(_posting(job), profile, job.cover_letter or "")
            try:
                res = _flow(job.site, job)(page, ctx)
            except Exception as e:  # noqa: BLE001
                log.exception("apply failed for %s", job.id)
                res = ApplyResult(job_id=job.id, status="error", note=str(e)[:500])

            if res.status == "ready_to_submit":
                db.set_status(job.id, "ready_to_submit", res.note)
                print(f"\n[job-agent] READY: {job.title} @ {job.company}. Review the form and click Submit. ({res.note})", flush=True)
                status, note = wait_for_submission(browser, start, settings.apply.submit_wait_minutes)
                res = ApplyResult(job_id=job.id, status=status, note=note)
            db.set_status(job.id, res.status, res.note, force=True)
            results[job.id] = res
            for p in browser.pages[start:]:
                if not p.is_closed():
                    p.close()
            human_delay()
    return results
