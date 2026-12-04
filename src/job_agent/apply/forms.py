"""Page snapshot (accessibility-style element list) and field filling, shared by all site flows."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from .. import config
from ..state import JobPosting, Profile
from . import answers as ans

log = logging.getLogger(__name__)

# Buttons the agent must never click: the human submits.
SUBMIT_RE = re.compile(r"\b(submit|send( application)?|confirm|finish|complete application|place order)\b", re.I)

SNAPSHOT_JS = r"""
(rootSel) => {
  const root = rootSel ? document.querySelector(rootSel) : document;
  if (!root) return [];
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 200);
  const labelFor = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { const lb = el.getAttribute('aria-labelledby');
      if (lb) t = lb.split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' '); }
    if (!t) { const fs = el.closest('fieldset'); const lg = fs && fs.querySelector('legend'); if (lg) t = lg.innerText; }
    if (!t) t = el.placeholder || el.name || '';
    return clean(t);
  };
  const groupLabel = el => {
    const fs = el.closest('fieldset'); const lg = fs && fs.querySelector('legend');
    if (lg) return clean(lg.innerText);
    const grp = el.closest('[role=radiogroup], [role=group]');
    if (grp) return clean(grp.getAttribute('aria-label') || (grp.querySelector('label,span,p') || {}).innerText);
    return clean(el.name);
  };
  let n = 0; const out = []; const radioGroups = {};
  const els = root.querySelectorAll('input, select, textarea, button, [role=button], a[href], [contenteditable=true]');
  for (const el of els) {
    const tag = el.tagName.toLowerCase(); const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'hidden') continue;
    if (type !== 'file' && !vis(el)) continue;
    if (el.disabled) continue;
    const id = 'ja' + (n++); el.setAttribute('data-ja-id', id);
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (tag === 'input' && type === 'radio') {
      const key = el.name || id;
      const optLabel = labelFor(el) || el.value;
      if (radioGroups[key]) { radioGroups[key].options.push(optLabel); radioGroups[key].radio_ids.push(id);
        if (el.checked) radioGroups[key].value = optLabel; continue; }
      const g = { id, kind: 'radio', label: groupLabel(el), options: [optLabel], radio_ids: [id],
                  value: el.checked ? optLabel : '', required };
      radioGroups[key] = g; out.push(g); continue;
    }
    if (tag === 'input' && type === 'checkbox') { out.push({ id, kind: 'checkbox', label: labelFor(el), value: el.checked ? 'true' : '', required }); continue; }
    if (tag === 'input' && type === 'file') { out.push({ id, kind: 'file', label: labelFor(el), value: el.files && el.files.length ? 'attached' : '', required }); continue; }
    if (tag === 'input' && ['submit', 'button'].includes(type)) { out.push({ id, kind: 'button', label: clean(el.value), type, value: '' }); continue; }
    if (tag === 'input' || tag === 'textarea' || el.isContentEditable && tag !== 'button') {
      out.push({ id, kind: tag === 'textarea' || el.isContentEditable ? 'textarea' : 'text', type, label: labelFor(el),
                 value: clean(el.value ?? el.innerText), required,
                 combobox: el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete') }); continue;
    }
    if (tag === 'select') {
      out.push({ id, kind: 'select', label: labelFor(el), required,
                 options: Array.from(el.options).map(o => clean(o.text)).filter(Boolean),
                 value: el.selectedIndex > 0 ? clean(el.options[el.selectedIndex].text) : '' }); continue;
    }
    const text = clean(el.innerText || el.getAttribute('aria-label') || el.value);
    if (!text) continue;
    out.push({ id, kind: tag === 'a' ? 'link' : 'button', label: text, type: type || (el.getAttribute('type') || ''), value: '' });
  }
  return out;
}
"""


def snapshot(page, root_selector: str | None = None) -> list[dict]:
    return page.evaluate(SNAPSHOT_JS, root_selector)


def render(elements: list[dict], max_links: int = 30, max_chars: int = 6000) -> str:
    lines, links = [], 0
    for e in elements:
        if e["kind"] == "link":
            links += 1
            if links > max_links:
                continue
        bits = [f"[{e['id']}] {e['kind']} {e['label']!r}"]
        if e.get("value"):
            bits.append(f"value={e['value'][:60]!r}")
        if e.get("options"):
            bits.append(f"options={e['options'][:15]}")
        if e.get("required"):
            bits.append("required")
        lines.append(" ".join(bits))
    return "\n".join(lines)[:max_chars]


def is_submit(el: dict) -> bool:
    label = el.get("label", "")
    if SUBMIT_RE.search(label):
        return True
    return el.get("type") == "submit" and bool(re.search(r"\bapply\b", label, re.I))


def loc(page, el_id: str):
    return page.locator(f'[data-ja-id="{el_id}"]').first


def fill_element(page, el: dict, value: str, resume_path: str | None = None) -> None:
    kind = el["kind"]
    if kind == "file":
        if resume_path:
            loc(page, el["id"]).set_input_files(resume_path)
        return
    if kind == "checkbox":
        if value.lower() in {"true", "yes", "y", "1", "checked"}:
            loc(page, el["id"]).check(force=True)
        return
    if kind == "radio":
        choice = ans.pick_option(value, el["options"])
        if choice is None:
            raise ValueError(f"{value!r} not in options {el['options']}")
        rid = el["radio_ids"][el["options"].index(choice)]
        loc(page, rid).check(force=True)
        return
    if kind == "select":
        choice = ans.pick_option(value, el["options"])
        if choice is None:
            raise ValueError(f"{value!r} not in options {el['options']}")
        loc(page, el["id"]).select_option(label=choice)
        return
    target = loc(page, el["id"])
    target.fill(value)
    if el.get("combobox"):  # typeahead (e.g. city) — pick the first suggestion
        page.wait_for_timeout(800)
        target.press("ArrowDown")
        target.press("Enter")


@dataclass
class FillContext:
    job: JobPosting
    profile: Profile
    resume_path: str
    cover_letter: str = ""
    answers: dict = field(default_factory=dict)
    use_llm: bool = True
    ask_human: bool = True


def _is_cover_letter(label: str) -> bool:
    return bool(re.search(r"cover letter|why (are you|do you want)|additional information|message to (the )?hiring", label, re.I))


def fill_container(page, root_selector: str | None, ctx: FillContext) -> list[dict]:
    """Fill every empty field in a container. Returns fields still unresolved."""
    elements = snapshot(page, root_selector)
    fields = [e for e in elements if e["kind"] in {"text", "textarea", "select", "radio", "checkbox", "file"}]
    pending: list[dict] = []
    for el in fields:
        if el.get("value"):
            continue
        if el["kind"] == "file":
            if re.search(r"resume|cv|curriculum", el["label"], re.I) or el.get("required"):
                _safe_fill(page, el, "resume", ctx)
            continue
        if el["kind"] == "checkbox" and not el.get("required"):
            continue  # don't tick optional boxes (newsletters, follow company)
        if el["kind"] == "textarea" and ctx.cover_letter and _is_cover_letter(el["label"]):
            _safe_fill(page, el, ctx.cover_letter, ctx)
            continue
        val = ans.lookup(el["label"], ctx.answers)
        if val and _safe_fill(page, el, val, ctx):
            continue
        pending.append(el)

    if pending and ctx.use_llm:
        try:
            guesses = ans.llm_answers(pending, ctx.profile, ctx.answers, ctx.job.title)
        except Exception as e:  # noqa: BLE001
            log.warning("LLM form answers failed: %s", e)
            guesses = {}
        still = []
        for el in pending:
            v = guesses.get(el["id"])
            if not (v and _safe_fill(page, el, v, ctx)):
                still.append(el)
        pending = still

    unresolved = []
    for el in pending:
        if ctx.ask_human and (el.get("required") or el["kind"] in {"radio", "select"}):
            opts = f" (options: {', '.join(el['options'][:10])})" if el.get("options") else ""
            reply = ans.ask_human(ctx.job.id, f"{el['label']}{opts}")
            if reply and _safe_fill(page, el, reply, ctx):
                continue
        unresolved.append(el)
    return unresolved


def _safe_fill(page, el: dict, value: str, ctx: FillContext) -> bool:
    try:
        fill_element(page, el, value, ctx.resume_path if el["kind"] == "file" else None)
        return True
    except Exception as e:  # noqa: BLE001
        log.debug("fill failed for %s (%s): %s", el.get("label"), el["kind"], e)
        return False


def make_context(job: JobPosting, profile: Profile, cover_letter: str = "") -> FillContext:
    s = config.load_settings()
    return FillContext(
        job=job, profile=profile, resume_path=str(s.resume_file()),
        cover_letter=cover_letter, answers=config.load_answers(),
    )


def element_by_id(elements: list[dict], el_id: str | None) -> dict | None:
    return next((e for e in elements if e["id"] == el_id), None) if el_id else None


def any_submit_visible(elements: list[dict]) -> bool:
    return any(e["kind"] in {"button", "link"} and is_submit(e) for e in elements)


def page_text(page, limit: int = 20000) -> str:
    try:
        return page.locator("body").inner_text(timeout=3000)[:limit]
    except Exception:  # noqa: BLE001
        return ""


def as_dict(x: Any) -> dict:
    return x if isinstance(x, dict) else dict(x)
