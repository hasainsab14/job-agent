# job-agent

Searches LinkedIn, Naukri, Indeed, Glassdoor and Google Jobs. Scores each posting against
your resume with Groq's free open-weight models (gpt-oss-20b / gpt-oss-120b), drafts a cover letter, and fills in the
application form in a real browser. **You approve every job and you click Submit.**

```
profile → scout → matcher → writer → ⏸ you review (dashboard) → applier → ⏸ you click Submit
```

| Agent | What it does | LLM |
|---|---|---|
| Profile | resume PDF → structured profile (cached) | 120B, once |
| Scout | JobSpy search, dedupe, hard filters | none |
| Matcher | local TF-IDF/embedding pre-filter → rubric score 0–100 | 20B |
| Writer | cover letter + screening answers, grounding check | 120B |
| Applier | site scripts (LinkedIn Easy Apply, Naukri) + ReAct agent for other ATS; **has no submit tool** | 120B |

## Setup
```bash
uv sync
uv run playwright install chromium
uv run job-agent init        # creates .env, data/preferences.yaml, data/answers.yaml
```
1. Add `GROQ_API_KEY` to `.env` (free key: https://console.groq.com/keys).
2. Copy your resume to `data/resume.pdf`.
3. Edit `data/preferences.yaml` (titles, locations, filters, threshold) and `data/answers.yaml` (contact info, CTC, notice period…).
4. Log in once per site in the agent's own browser profile: `uv run job-agent login linkedin` (and `naukri`).

## Use
```bash
uv run job-agent search --dry-run   # search + filter only, no LLM, nothing saved
uv run job-agent search             # full run; pauses for your review
uv run job-agent ui                 # dashboard: approve/skip, answer questions, track status
uv run job-agent apply              # (or the dashboard button) fill approved applications
uv run job-agent status             # counts + tokens used in 24h
uv run job-agent schedule --hour 9 --install   # daily search via launchd
```

When applying, the browser fills each form and stops. Review it, then click **Submit**.
The agent detects the confirmation and marks the job applied. If a form asks something it doesn't
know, the question appears in the dashboard's **Questions** tab. Your answer is saved to `answers.yaml`.

**Naukri:** its Apply button submits immediately, so the agent highlights it and *you* click.
If a questionnaire opens, the agent types the answers and you press Save.

## Notes
- LinkedIn and Naukri don't allow automation in their terms. Keep the daily caps low (`apply.daily_cap_per_site`).
- Site selectors live in `src/job_agent/apply/linkedin.py` and `naukri.py`. Expect to update them when the sites change.
- Optional: `uv sync --extra embed` uses sentence-transformers for the pre-filter instead of TF-IDF.
- Tests: `uv run pytest`
