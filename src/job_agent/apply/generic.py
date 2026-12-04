"""Generic ATS (Greenhouse, Lever, Workday, company sites): deterministic fill, then a ReAct loop."""
from __future__ import annotations

import logging
import re
from typing import Literal

from pydantic import BaseModel

from .. import config
from ..llm import BudgetExceeded, llm_json, prompt
from ..state import ApplyResult
from . import answers as ans
from . import forms

log = logging.getLogger(__name__)


class Action(BaseModel):
    thought: str = ""
    tool: Literal["fill", "select", "check", "upload_resume", "click", "lookup_answer",
                  "ask_human", "ready_for_submit", "give_up"]
    id: str | None = None
    value: str | None = None
    question: str | None = None


def execute(page, action: Action, elements: list[dict], ctx: forms.FillContext) -> str:
    """Run one tool call. Returns an observation string for the next turn."""
    el = forms.element_by_id(elements, action.id)
    t = action.tool
    if t == "lookup_answer":
        return f"saved answer: {ans.lookup(action.question or '', ctx.answers) or 'NONE'}"
    if t == "ask_human":
        if re.search(r"\b(fields?|ids?|elements?|selectors?|form|page|click|button)\b", action.question or "", re.I):
            return "REFUSED: ask the human only for personal facts. Inspect the elements yourself, or give_up."
        reply = ans.ask_human(ctx.job.id, action.question or "")
        return f"human answered: {reply}" if reply else "human did not answer; leave it for them"
    if el is None:
        return f"error: no element with id {action.id}"
    if t == "click":
        if forms.is_submit(el):
            return "BLOCKED: that is a submit button. Use ready_for_submit instead."
        n_pages = len(page.context.pages)
        forms.loc(page, el["id"]).click()
        page.wait_for_timeout(1500)
        if len(page.context.pages) > n_pages:
            return "clicked; a new tab opened (switched to it)"
        return "clicked"
    if t == "upload_resume":
        forms.fill_element(page, {**el, "kind": "file"}, "", ctx.resume_path)
        return "resume attached"
    if t == "check":
        forms.fill_element(page, {**el, "kind": "checkbox"}, "true")
        return "checked"
    if t in ("fill", "select"):
        forms.fill_element(page, el, action.value or "")
        return f"set to {action.value!r}"
    return "ok"


def apply_on(page, ctx: forms.FillContext) -> ApplyResult:
    """Fill the application on the current page. Never submits."""
    s = config.load_settings().apply
    system = prompt("applier_system")
    history: list[str] = []
    for step in range(s.max_react_steps):
        page = page.context.pages[-1]  # follow newly opened tabs
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:  # noqa: BLE001
            pass

        # cheap deterministic pass first (answers.yaml + one batched LLM call)
        if step == 0 or (history and history[-1].startswith("clicked")):
            unresolved = forms.fill_container(page, None, ctx)
        else:
            unresolved = []
        elements = forms.snapshot(page)
        if not unresolved and forms.any_submit_visible(elements) and any(
            e["kind"] in {"text", "textarea", "file"} and e.get("value") for e in elements
        ):
            return ApplyResult(job_id=ctx.job.id, status="ready_to_submit", note="form filled")

        user = (
            f"JOB: {ctx.job.title} at {ctx.job.company}\nCANDIDATE:\n{ctx.profile.compact()}\n\n"
            f"PAGE: {page.url}\nELEMENTS:\n{forms.render(elements)}\n\n"
            f"PREVIOUS ACTIONS:\n" + ("\n".join(history[-6:]) or "(none)")
        )
        try:
            action = llm_json(system, user, Action, role="write", node="applier")
        except BudgetExceeded:
            return ApplyResult(job_id=ctx.job.id, status="needs_manual", note="LLM budget reached")
        log.info("applier step %d: %s %s %s", step, action.tool, action.id or "", action.thought)
        if action.tool == "ready_for_submit":
            return ApplyResult(job_id=ctx.job.id, status="ready_to_submit", note=action.thought)
        if action.tool == "give_up":
            return ApplyResult(job_id=ctx.job.id, status="needs_manual", note=action.thought or "agent gave up")
        try:
            obs = execute(page, action, elements, ctx)
        except Exception as e:  # noqa: BLE001
            obs = f"error: {e}"
        history.append(f"{action.tool}({action.id or action.question or ''}, {action.value or ''}) -> {obs}")
    return ApplyResult(job_id=ctx.job.id, status="needs_manual", note=f"stopped after {s.max_react_steps} steps")


def apply(page, ctx: forms.FillContext) -> ApplyResult:
    url = ctx.job.url_direct or ctx.job.url
    page.goto(url, wait_until="domcontentloaded")
    return apply_on(page, ctx)
