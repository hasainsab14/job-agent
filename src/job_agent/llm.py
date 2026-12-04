"""LiteLLM wrapper: model routing (score/write), JSON output, fallback, token logging, budget."""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from string import Template
from typing import Iterator, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from . import config, db

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
Role = Literal["score", "write"]


class BudgetExceeded(RuntimeError):
    pass


class LLMError(RuntimeError):
    """One call failed; the caller may skip that item and continue."""


class ConfigError(RuntimeError):
    """Model name or API key is wrong; the whole run should stop."""


def _short(e: Exception) -> str:
    msg = str(e)
    m = re.search(r'"message":\s*"([^"]+)"', msg)
    return (m.group(1) if m else msg.splitlines()[0] if msg else type(e).__name__)[:300]


@dataclass
class RunCtx:
    run_id: str
    max_calls: int
    calls: int = 0


_ctx: ContextVar[RunCtx | None] = ContextVar("job_agent_run", default=None)


@contextmanager
def run_context(run_id: str, max_calls: int | None = None) -> Iterator[RunCtx]:
    if max_calls is None:
        max_calls = config.load_settings().match.max_llm_calls_per_run
    token = _ctx.set(RunCtx(run_id, max_calls))
    try:
        yield _ctx.get()  # type: ignore[misc]
    finally:
        _ctx.reset(token)


def current_run_id() -> str | None:
    c = _ctx.get()
    return c.run_id if c else None


def prompt(name: str, **vars: str) -> str:
    text = (config.PROMPTS_DIR / f"{name}.md").read_text()
    return Template(text).safe_substitute(**vars)


def _charge() -> None:
    ctx = _ctx.get()
    if ctx:
        if ctx.calls >= ctx.max_calls:
            raise BudgetExceeded(f"LLM call budget of {ctx.max_calls} reached for run {ctx.run_id}")
        ctx.calls += 1


def _with_rate_limit_wait(litellm, model: str, kwargs: dict, max_wait_s: float = 90):
    """Groq's free tier has small per-minute token limits: wait out a 429 instead of failing over."""
    waited = 0.0
    while True:
        try:
            return litellm.completion(model=model, **kwargs)
        except litellm.RateLimitError as e:
            m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", str(e))
            delay = 10.0
            if m:
                delay = float(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
            # Daily caps say "try again in 20m…": don't sleep through those, fall back instead.
            if waited + delay > max_wait_s:
                raise
            log.info("rate limited on %s, waiting %.1fs", model, delay + 0.5)
            time.sleep(delay + 0.5)
            waited += delay + 0.5


def complete(messages: list[dict], role: Role = "write", json_mode: bool = False,
             node: str = "", temperature: float = 0.2) -> str:
    import litellm

    litellm.suppress_debug_info = True
    settings = config.load_settings()
    model = getattr(settings.models, role)

    kwargs: dict = dict(messages=messages, temperature=temperature, num_retries=1, timeout=120)
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    primary = dict(kwargs)
    if "gpt-oss" in model:
        primary["reasoning_effort"] = "low"  # reasoning tokens count against Groq's per-minute limit
    try:
        resp = _with_rate_limit_wait(litellm, model, primary)
    except (litellm.NotFoundError, litellm.AuthenticationError, litellm.PermissionDeniedError) as e:
        # Wrong model name or key: every call will fail, so stop the run instead of retrying per job.
        raise ConfigError(f"{model}: {_short(e)}. Fix `models` in data/preferences.yaml or GROQ_API_KEY in .env.") from e
    except (litellm.RateLimitError, litellm.ServiceUnavailableError, litellm.Timeout,
            litellm.APIConnectionError, litellm.InternalServerError) as e:
        fb = settings.models.fallback
        if not fb or fb == model:
            raise LLMError(f"{model}: {_short(e)}") from e
        log.warning("%s unavailable (%s); falling back to %s", model, type(e).__name__, fb)
        try:
            resp = litellm.completion(model=fb, **kwargs)
        except Exception as e2:  # noqa: BLE001
            raise LLMError(f"{model} and fallback {fb} failed: {_short(e2)}") from e2
    except Exception as e:  # noqa: BLE001 - e.g. bad request for one prompt; skip that job
        raise LLMError(f"{model}: {_short(e)}") from e

    usage = getattr(resp, "usage", None)
    db.record_llm_call(
        current_run_id(), node, getattr(resp, "model", model) or model,
        getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0,
    )
    return resp.choices[0].message.content or ""


def parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def llm_json(system: str, user: str, schema: type[T], role: Role = "write", node: str = "") -> T:
    """Ask for JSON matching `schema`; one repair retry on invalid output."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_err: Exception | None = None
    for _ in range(2):
        _charge()
        text = complete(messages, role=role, json_mode=True, node=node)
        try:
            return schema.model_validate(parse_json(text))
        except (json.JSONDecodeError, ValidationError) as e:
            last_err = e
            messages += [
                {"role": "assistant", "content": text},
                {"role": "user", "content": f"That was not valid JSON for the schema ({e}). Reply with only the JSON object."},
            ]
    raise LLMError(f"invalid JSON from model after retry: {last_err}")
