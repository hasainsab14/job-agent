"""LinkedIn Easy Apply: walk the modal step by step, stop when 'Submit application' is visible.

Selectors change; keep them all here.
"""
from __future__ import annotations

import logging
import re

from ..state import ApplyResult
from . import forms, generic
from .browser import human_delay

log = logging.getLogger(__name__)

APPLY_BTN = "button.jobs-apply-button, button[aria-label*='Easy Apply'], button[aria-label*='Apply to']"
MODAL = "div.jobs-easy-apply-modal, div[data-test-modal][role='dialog'], div[role='dialog']"
NEXT = "button[aria-label='Continue to next step']"
REVIEW = "button[aria-label='Review your application']"
SUBMIT = "button[aria-label='Submit application']"
ERRORS = ".artdeco-inline-feedback--error"
DONE_RE = re.compile(r"application (was )?sent|application submitted|you applied", re.I)


def needs_login(page) -> bool:
    return bool(re.search(r"/(login|authwall|checkpoint|uas/login)", page.url))


def apply(page, ctx: forms.FillContext) -> ApplyResult:
    from .browser import is_logged_in

    jid = ctx.job.id
    if not is_logged_in(page.context, "linkedin"):
        return ApplyResult(job_id=jid, status="needs_manual",
                           note="LinkedIn signed the agent's browser out. Run: job-agent login linkedin, or apply via the Posting link.")
    page.goto(ctx.job.url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if needs_login(page):
        return ApplyResult(job_id=jid, status="needs_manual", note="Not logged in. Run: job-agent login linkedin")

    btn = page.locator(APPLY_BTN).first
    try:
        btn.wait_for(state="visible", timeout=10000)
    except Exception:  # noqa: BLE001
        if DONE_RE.search(forms.page_text(page, 5000)):
            return ApplyResult(job_id=jid, status="applied", note="already applied")
        return ApplyResult(job_id=jid, status="needs_manual", note="No apply button (job closed?)")

    label = (btn.inner_text() or btn.get_attribute("aria-label") or "").lower()
    if "easy apply" not in label:
        # External apply: LinkedIn opens the company's site in a new tab.
        with page.context.expect_page(timeout=15000) as new_page:
            btn.click()
        ext = new_page.value
        ext.wait_for_load_state("domcontentloaded")
        return generic.apply_on(ext, ctx)

    btn.click()
    page.locator(MODAL).first.wait_for(state="visible", timeout=10000)
    stuck = 0
    for _ in range(12):
        page.wait_for_timeout(1200)
        if page.locator(SUBMIT).first.is_visible():
            return ApplyResult(job_id=jid, status="ready_to_submit", note="Easy Apply filled — review and click Submit")
        unresolved = forms.fill_container(page, MODAL, ctx)
        human_delay()
        nxt = page.locator(REVIEW).first if page.locator(REVIEW).first.is_visible() else page.locator(NEXT).first
        if not nxt.is_visible():
            break
        before = forms.page_text(page, 3000)
        nxt.click()
        page.wait_for_timeout(1500)
        if page.locator(ERRORS).count() and forms.page_text(page, 3000) == before:
            stuck += 1
            if stuck >= 2:
                missing = ", ".join(e["label"] for e in unresolved[:5]) or "see form"
                return ApplyResult(job_id=jid, status="ready_to_submit",
                                   note=f"Needs your input on: {missing}. Finish the form and click Submit.")
        else:
            stuck = 0
    return ApplyResult(job_id=jid, status="ready_to_submit", note="Check the form, then click Submit")
