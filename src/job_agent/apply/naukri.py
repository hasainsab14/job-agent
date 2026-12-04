"""Naukri. Its 'Apply' button submits immediately, so the agent never clicks it.

Flow: open the job, highlight Apply for you. If it redirects to a company site, hand off
to the generic agent. If Naukri's questionnaire drawer opens, the agent types answers
into it and you press Save/Send.
"""
from __future__ import annotations

import logging
import re
import time

from .. import config
from ..state import ApplyResult
from . import answers as ans
from . import forms, generic

log = logging.getLogger(__name__)

APPLY_BTN = "#apply-button, button.apply-button, button:has-text('Apply')"
COMPANY_SITE_BTN = "#company-site-button, button:has-text('Apply on company site')"
DRAWER = "[class*='chatbot_Drawer'], [class*='chatbot_DrawerContentWrapper']"
BOT_MSG = "[class*='botMsg'], [class*='chatbot_ListItem'] [class*='botItem']"
INPUT = "[class*='chatbot_DrawerContentWrapper'] [contenteditable='true'], [class*='chatbot_DrawerContentWrapper'] input[type='text']"
DONE_RE = re.compile(r"applied to|successfully applied|you have applied|already applied", re.I)


def apply(page, ctx: forms.FillContext) -> ApplyResult:
    jid = ctx.job.id
    page.goto(ctx.job.url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if "login" in page.url:
        return ApplyResult(job_id=jid, status="needs_manual", note="Not logged in. Run: job-agent login naukri")

    ext = page.locator(COMPANY_SITE_BTN).first
    if ext.count() and ext.is_visible():
        with page.context.expect_page(timeout=15000) as new_page:
            ext.click()  # only opens the company site; does not apply
        p2 = new_page.value
        p2.wait_for_load_state("domcontentloaded")
        return generic.apply_on(p2, ctx)

    if DONE_RE.search(forms.page_text(page, 5000)):
        return ApplyResult(job_id=jid, status="applied", note="already applied")

    btn = page.locator(APPLY_BTN).first
    if not btn.count():
        return ApplyResult(job_id=jid, status="needs_manual", note="No apply button found")
    btn.evaluate("el => { el.style.outline = '4px solid #f59e0b'; el.scrollIntoView({block: 'center'}); }")
    print(f"[job-agent] Naukri: click the highlighted Apply button for '{ctx.job.title}'. "
          "If questions appear, the agent will type answers; you press Save.", flush=True)

    # Help with the questionnaire while the user drives the Apply click.
    deadline = time.time() + config.load_settings().apply.submit_wait_minutes * 60
    answered: set[str] = set()
    while time.time() < deadline and not page.is_closed():
        if DONE_RE.search(forms.page_text(page, 5000)):
            return ApplyResult(job_id=jid, status="applied", note="Naukri confirmed")
        drawer = page.locator(DRAWER).first
        if drawer.count() and drawer.is_visible():
            msgs = page.locator(BOT_MSG)
            question = msgs.nth(msgs.count() - 1).inner_text().strip() if msgs.count() else ""
            box = page.locator(INPUT).first
            if question and question not in answered and box.count():
                val = ans.lookup(question, ctx.answers)
                if not val:
                    guess = ans.llm_answers([{"id": "q", "kind": "text", "label": question}],
                                            ctx.profile, ctx.answers, ctx.job.title)
                    val = guess.get("q")
                if val:
                    box.click()
                    box.fill(val) if box.evaluate("el => el.tagName") == "INPUT" else page.keyboard.type(val)
                answered.add(question)
        page.wait_for_timeout(2000)
    return ApplyResult(job_id=jid, status="needs_manual", note="Did not see a Naukri confirmation")
