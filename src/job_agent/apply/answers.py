"""Resolve form questions from answers.yaml, the LLM (profile-grounded), or the human."""
from __future__ import annotations

import difflib
import logging
import re
import time
from typing import Any

from pydantic import BaseModel

from .. import config, db
from ..llm import llm_json, prompt
from ..state import Profile

log = logging.getLogger(__name__)


def _get(d: dict, dotted: str) -> str:
    cur: Any = d
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return "" if cur is None else str(cur).strip()


# (pattern on normalized question, answers.yaml key or callable)
RULES: list[tuple[str, Any]] = [
    (r"\bfirst name\b|\bgiven name\b", "contact.first_name"),
    (r"\blast name\b|\bsurname\b|\bfamily name\b", "contact.last_name"),
    (r"^(full )?name\b|\byour name\b", lambda a: f"{_get(a, 'contact.first_name')} {_get(a, 'contact.last_name')}".strip()),
    (r"e-?mail", "contact.email"),
    (r"\b(phone|mobile|contact number)\b", "contact.phone"),
    (r"linkedin", "links.linkedin"),
    (r"github", "links.github"),
    (r"portfolio|personal (website|site)|^website", "links.portfolio"),
    (r"notice period|how soon can you (join|start)|earliest start", "work.notice_period_days"),
    (r"current (ctc|salary|compensation|annual)", "work.current_ctc"),
    (r"expected (ctc|salary|compensation)|salary expectation|desired (salary|pay)", "work.expected_ctc"),
    (r"sponsor", "work.require_sponsorship"),
    (r"authori[sz]ed to work|legally (authori[sz]ed|eligible|allowed) to work|work permit|right to work", "work.work_authorization"),
    (r"relocat", "work.willing_to_relocate"),
    (r"\bremote\b.*(ok|comfortable|willing|open)|(open|willing|comfortable).*\bremote\b", "work.open_to_remote"),
    (r"total (years of )?(professional |work )?experience|overall experience|how many years of (professional |work )?experience do you have\??$|^(total )?years of (professional |work )?experience$", "work.total_experience_years"),
    (r"\b(current )?(city|location)\b|where are you (based|located)", "contact.city"),
]


def normalize(q: str) -> str:
    q = re.sub(r"[\*∗]+", " ", q.lower())  # required-field asterisks
    return re.sub(r"\s+", " ", q).strip(" ?:.")


def lookup(question: str, answers: dict | None = None) -> str | None:
    """Saved answer for a question, or None. No LLM."""
    answers = config.load_answers() if answers is None else answers
    q = normalize(question)
    if not q:
        return None
    custom = {normalize(k): str(v) for k, v in (answers.get("custom") or {}).items() if v not in (None, "")}
    if q in custom:
        return custom[q]
    close = difflib.get_close_matches(q, list(custom), n=1, cutoff=0.88)
    if close:
        return custom[close[0]]
    for pattern, key in RULES:
        if re.search(pattern, q):
            val = key(answers) if callable(key) else _get(answers, key)
            return val or None
    return None


def pick_option(value: str, options: list[str]) -> str | None:
    """Map a free answer onto one of the allowed options."""
    if not options:
        return value
    opts = [o for o in options if o and not re.match(r"^(select|choose|--)", o.strip().lower())]
    v = value.strip().lower()
    for o in opts:
        if o.strip().lower() == v:
            return o
    yes = v in {"yes", "y", "true"}
    no = v in {"no", "n", "false"}
    for o in opts:
        ol = o.strip().lower()
        if (yes and ol.startswith("yes")) or (no and ol.startswith("no")):
            return o
    if re.fullmatch(r"\d+(\.\d+)?", v):  # numeric answer onto ranges like "3-5 years"
        n = float(v)
        for o in opts:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
            if len(nums) == 2 and nums[0] <= n <= nums[1]:
                return o
            if len(nums) == 1 and ("+" in o or "more" in o.lower()) and n >= nums[0]:
                return o
    close = difflib.get_close_matches(v, [o.lower() for o in opts], n=1, cutoff=0.6)
    if close:
        return next(o for o in opts if o.lower() == close[0])
    return None


class _FormAnswers(BaseModel):
    answers: dict[str, str | None] = {}


def llm_answers(fields: list[dict], profile: Profile, answers: dict, job_title: str) -> dict[str, str]:
    """One LLM call for all unresolved fields on a step. Returns id -> value (only confident ones)."""
    if not fields:
        return {}
    import yaml

    lines = []
    for f in fields:
        opts = f" options={f['options']}" if f.get("options") else ""
        lines.append(f"- id={f['id']} type={f['kind']} label={f['label']!r}{opts}")
    saved = {k: v for k, v in answers.items() if k != "custom"}
    user = (
        f"JOB: {job_title}\n\nCANDIDATE:\n{profile.compact()}\n\n"
        f"SAVED ANSWERS:\n{yaml.safe_dump(saved, sort_keys=False)}\n"
        f"CUSTOM ANSWERS:\n{yaml.safe_dump(answers.get('custom') or {}, sort_keys=False)}\n"
        f"FIELDS:\n" + "\n".join(lines)
    )
    out = llm_json(prompt("form_answer"), user, _FormAnswers, role="write", node="applier")
    result = {}
    for f in fields:
        v = out.answers.get(f["id"])
        if v in (None, "", "null"):
            continue
        if f.get("options"):
            v = pick_option(str(v), f["options"])
            if v is None:
                continue
        result[f["id"]] = str(v)
    return result


def ask_human(job_id: str | None, question: str, timeout_s: float | None = None) -> str | None:
    """Post a question to the dashboard and wait for an answer. Saves it to answers.yaml."""
    if timeout_s is None:
        timeout_s = config.load_settings().apply.question_wait_seconds
    qid = db.ask_question(job_id, question)
    log.info("waiting for your answer in the dashboard (Questions tab): %s", question)
    print(f"\n[job-agent] Question for you (answer in dashboard → Questions): {question}", flush=True)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        q = db.get_question(qid)
        if q and q.answer is not None:
            config.save_custom_answer(question, q.answer)
            return q.answer
        time.sleep(2)
    return None
