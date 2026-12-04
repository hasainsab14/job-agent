"""Streamlit dashboard: pipeline overview, review matches, answer agent questions, track applications."""
from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st
import yaml

from job_agent import config, db, runlock

st.set_page_config(page_title="AI job agent", page_icon=":material/work:", layout="wide")
db.init_db()

settings = config.load_settings()
THRESHOLD = settings.match.threshold
SITE_LABELS = {"linkedin": "LinkedIn", "naukri": "Naukri", "indeed": "Indeed", "glassdoor": "Glassdoor",
               "google": "Google Jobs", "zip_recruiter": "ZipRecruiter"}
FUNNEL_COLORS = ["#312E81", "#3730A3", "#4338CA", "#4F46E5", "#6366F1", "#16A34A"]
APPLIED = {"applied", "interview", "rejected", "offer"}
HARD_FILTER_NOTES = ("excluded", "requires", "title filter")


def launch(*args: str) -> None:
    """Run a CLI command in the background, logging to data/logs."""
    log = config.logs_dir() / f"{args[0]}-{datetime.now():%Y%m%d-%H%M%S}.log"
    with open(log, "w") as fh:
        subprocess.Popen([sys.executable, "-m", "job_agent.cli", *args], stdout=fh, stderr=subprocess.STDOUT,
                         cwd=str(config.home()))
    st.toast(f"Started `job-agent {' '.join(args)}`", icon=":material/rocket_launch:")


def tag(text: str) -> str:
    """Make arbitrary text safe inside a :color-badge[...] directive."""
    return re.sub(r"[\[\]:]", " ", str(text)).strip()


def badges(items: list[str], color: str, limit: int = 10) -> str:
    return " ".join(f":{color}-badge[{tag(i)}]" for i in items[:limit] if tag(i))


def score_color(score: int | None) -> str:
    if score is None:
        return "gray"
    return "green" if score >= 85 else "blue" if score >= THRESHOLD else "orange"


def site_name(site: str) -> str:
    return SITE_LABELS.get(site, site.title())


# ---------------- data ----------------
jobs = db.all_jobs()
hard_filtered = [j for j in jobs if j.status == "archived" and j.note and j.note.startswith(HARD_FILTER_NOTES)]
scored = [j for j in jobs if j.score is not None]
strong = [j for j in scored if j.score >= THRESHOLD]
drafted = [j for j in jobs if j.cover_letter]
applied = [j for j in jobs if j.status in APPLIED]
pending = sorted((j for j in jobs if j.status == "pending_review"), key=lambda j: -(j.score or 0))
approved = [j for j in jobs if j.status == "approved"]
open_qs = db.open_questions()
toks = db.tokens_since(db.now() - timedelta(hours=24))
toks_all = db.tokens_since(db.now() - timedelta(days=3650))
search_pid, apply_pid = runlock.running_pid("search"), runlock.running_pid("apply")

# ---------------- sidebar ----------------
with st.sidebar:
    st.header("Control panel", icon=":material/smart_toy:")
    if search_pid:
        st.info(runlock.progress("search") or "Starting…", title="Search running", icon=":material/sync:")
    if apply_pid:
        st.info(runlock.progress("apply") or "Starting…", title="Applying", icon=":material/sync:")
    if not (search_pid or apply_pid):
        st.badge("All agents idle", icon=":material/pause_circle:", color="gray")

    if st.button("Run search now", icon=":material/travel_explore:", width="stretch", type="primary",
                 disabled=bool(search_pid)):
        launch("search")
    if st.button(f"Apply to approved ({len(approved)})", icon=":material/send:", width="stretch",
                 disabled=not approved or bool(apply_pid),
                 help="Opens a browser, fills each form, and waits for you to click Submit."):
        launch("apply")
    if st.button("Refresh", icon=":material/refresh:", width="stretch"):
        st.rerun()

    screenshot = st.toggle("Screenshot mode", key="screenshot",
                           help="Hides cover letters, logs, settings and other personal details.")

    st.metric("LLM tokens used", f"{sum(toks_all.values()):,}", border=True,
              help="All runs so far, on Groq's free tier.")
    st.caption(f"Last 24h: {sum(toks.values()):,}")
    if not screenshot:
        for m, t in toks_all.items():
            st.caption(f"{m}: {t:,}")

    if open_qs:
        st.warning(f"{len(open_qs)} question(s) waiting for you in the Questions tab.", icon=":material/help:")

    logs = sorted(config.logs_dir().glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    if logs and not screenshot:
        with st.expander("Latest log", icon=":material/terminal:"):
            st.caption(logs[0].name)
            st.code(logs[0].read_text()[-4000:] or "(empty)")

# ---------------- header ----------------
st.title("AI job hunting agent", icon=":material/work:")
st.markdown(
    "Five agents search the job boards, score every posting against my resume, write tailored cover letters "
    "and fill in the applications. **I approve each job and click Submit myself.**"
)
st.markdown(
    ":violet-badge[:material/account_tree: LangGraph] :blue-badge[:material/bolt: Groq · gpt-oss] "
    ":green-badge[:material/travel_explore: JobSpy] :orange-badge[:material/web: Playwright] "
    ":red-badge[:material/dashboard: Streamlit] :gray-badge[:material/person_check: Human in the loop]"
)

# ---------------- KPIs ----------------
with st.grid(6, min_column_width=150, gap="small"):
    st.metric("Jobs found", f"{len(jobs):,}", border=True, height="stretch",
              help="Unique postings across all boards, after de-duplication.")
    st.metric("Passed my filters", f"{len(jobs) - len(hard_filtered):,}", border=True, height="stretch",
              help="Experience band, excluded companies and keywords.")
    st.metric("Scored by AI", f"{len(scored):,}", border=True, height="stretch",
              help="The closest matches, scored 0–100 by gpt-oss-20b against a rubric.")
    st.metric(f"Strong matches (≥{THRESHOLD})", f"{len(strong):,}", border=True, height="stretch")
    st.metric("Cover letters drafted", f"{len(drafted):,}", border=True, height="stretch")
    st.metric("LLM cost", "$0.00", border=True, height="stretch",
              help=f"Groq free tier · {sum(toks_all.values()):,} tokens used so far.")

# ---------------- charts ----------------
c1, c2, c3 = st.columns([5, 4, 4])
with c1, st.container(border=True, height="stretch"):
    st.subheader("Pipeline", icon=":material/filter_alt:")
    stages = [
        ("Found", len(jobs)),
        ("Passed filters", len(jobs) - len(hard_filtered)),
        ("Scored by AI", len(scored)),
        (f"Score ≥ {THRESHOLD}", len(strong)),
        ("Cover letter drafted", len(drafted)),
        ("Applied", len(applied)),
    ]
    st.echarts_chart(
        {
            "tooltip": {"trigger": "item"},
            "series": [{
                "type": "funnel", "sort": "none", "minSize": "12%", "gap": 3,
                "left": "2%", "width": "58%", "top": 8, "bottom": 8, "funnelAlign": "left",
                "label": {"show": True, "position": "right", "formatter": "{c}  {b}",
                          "fontWeight": 600, "fontSize": 12},
                "labelLine": {"show": False},
                "itemStyle": {"borderWidth": 0},
                "data": [{"name": n, "value": v, "itemStyle": {"color": c}}
                         for (n, v), c in zip(stages, FUNNEL_COLORS)],
            }],
        },
        height=300,
        alt="Funnel of jobs from found to applied",
    )

with c2, st.container(border=True, height="stretch"):
    st.subheader("Where jobs came from", icon=":material/public:")
    sites = Counter(site_name(j.site) for j in jobs).most_common()
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis"},
            "grid": {"left": 8, "right": 24, "top": 8, "bottom": 8, "containLabel": True},
            "xAxis": {"type": "value", "splitLine": {"show": False}},
            "yAxis": {"type": "category", "inverse": True, "data": [s for s, _ in sites]},
            "series": [{"type": "bar", "data": [n for _, n in sites], "barWidth": "55%",
                        "label": {"show": True, "position": "right"},
                        "itemStyle": {"borderRadius": [0, 6, 6, 0]}}],
        },
        height=300,
        alt="Jobs found per job board",
    )

with c3, st.container(border=True, height="stretch"):
    st.subheader("Match scores", icon=":material/insights:")
    bins = [("<50", 0, 49), ("50–64", 50, 64), (f"65–{THRESHOLD - 1}", 65, THRESHOLD - 1),
            (f"{THRESHOLD}–84", THRESHOLD, 84), ("85–94", 85, 94), ("95+", 95, 100)]
    counts = [sum(lo <= (j.score or 0) <= hi for j in scored) for _, lo, hi in bins]
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis"},
            "grid": {"left": 8, "right": 8, "top": 16, "bottom": 8, "containLabel": True},
            "xAxis": {"type": "category", "data": [b for b, _, _ in bins],
                      "axisLabel": {"interval": 0, "fontSize": 11}},
            "yAxis": {"type": "value", "splitLine": {"show": False}},
            "series": [{"type": "bar", "barWidth": "60%", "label": {"show": True, "position": "top"},
                        "itemStyle": {"borderRadius": [6, 6, 0, 0]},
                        "data": [{"value": c, "itemStyle": {"color": "#16A34A" if lo >= THRESHOLD else "#94A3B8"}}
                                 for c, (_, lo, _) in zip(counts, bins)]}],
        },
        height=300,
        alt="Distribution of AI match scores",
    )

# ---------------- tabs ----------------
tab_matches, tab_apps, tab_q, tab_settings = st.tabs([
    f":material/star: Matches ({len(pending)})",
    f":material/assignment_turned_in: Applications ({len(applied)})",
    f":material/help: Questions ({len(open_qs)})",
    ":material/tune: Settings",
])

with tab_matches:
    if not pending:
        if search_pid:
            st.info("Matches appear here once scoring and cover letters finish (about 10–15 min on Groq's free tier).",
                    title="A search is running", icon=":material/hourglass_top:")
        else:
            st.caption("No matches waiting. Run a search from the sidebar.")
    waiting_letter = [j for j in jobs if j.status == "new" and j.score is not None]
    if waiting_letter:
        st.caption(f"{len(waiting_letter)} scored job(s) are waiting for a cover letter.")

    for job in pending:
        m = job.match or {}
        with st.container(border=True, key=f"card-{job.id}"):
            head, actions = st.columns([7, 3], vertical_alignment="center")
            with head:
                st.markdown(f"#### :{score_color(job.score)}[{job.score}] &nbsp; {job.title}")
                meta = [f":material/apartment: {job.company}" if job.company else "",
                        f":material/location_on: {job.location}" if job.location else "",
                        f":material/payments: {job.salary}" if job.salary else ""]
                st.markdown(" &nbsp;·&nbsp; ".join(x for x in meta if x) + f" &nbsp; :gray-badge[{site_name(job.site)}]")
            with actions, st.container(horizontal=True, horizontal_alignment="right"):
                if st.button("Approve", icon=":material/check:", type="primary", key=f"ap-{job.id}"):
                    db.update_job(job.id, cover_letter=st.session_state.get(f"cl-{job.id}", job.cover_letter))
                    db.set_status(job.id, "approved")
                    st.rerun()
                if st.button("Skip", icon=":material/close:", key=f"sk-{job.id}"):
                    db.set_status(job.id, "skipped")
                    st.rerun()
                st.link_button("Posting", job.url, icon=":material/open_in_new:")

            if m.get("matched_skills"):
                st.markdown("**Matched** &nbsp;" + badges(m["matched_skills"], "green"))
            if m.get("missing_skills"):
                st.markdown("**Gaps** &nbsp;" + badges(m["missing_skills"], "orange", 6))
            if m.get("reasons"):
                st.caption(" · ".join(m["reasons"][:3]))
            if m.get("red_flags"):
                st.markdown(badges(m["red_flags"], "red", 4))

            with st.expander("Cover letter and screening answers", icon=":material/edit_note:"):
                if screenshot:
                    st.caption("Hidden in screenshot mode.")
                else:
                    if job.ungrounded:
                        st.warning("; ".join(job.ungrounded), title="Check these claims (not found in your resume)",
                                   icon=":material/fact_check:")
                    st.text_area("Cover letter", job.cover_letter or "", height=220, key=f"cl-{job.id}")
                    for q, a in (job.answers or {}).items():
                        st.markdown(f"**{q}**  \n{a}")
                    st.caption("Job description")
                    st.text(job.description[:4000] or "(none)")

    if approved:
        st.subheader(f"Approved, waiting to apply ({len(approved)})", icon=":material/schedule_send:")
        for job in approved:
            with st.container(horizontal=True, vertical_alignment="center", border=True):
                st.markdown(f":{score_color(job.score)}[**{job.score}**] &nbsp; {job.title} — {job.company} "
                            f":gray-badge[{site_name(job.site)}]", width="stretch")
                if st.button("Undo", icon=":material/undo:", key=f"un-{job.id}"):
                    db.set_status(job.id, "pending_review")
                    st.rerun()

with tab_apps:
    tracked = db.jobs_with_status("applying", "ready_to_submit", "applied", "needs_manual", "error",
                                  "interview", "rejected", "offer", "skipped")
    if not tracked:
        st.caption("Nothing applied yet.")
    else:
        df = pd.DataFrame([{
            "id": j.id, "status": j.status, "score": j.score, "title": j.title, "company": j.company,
            "site": site_name(j.site), "note": "" if screenshot else (j.note or ""), "updated": j.updated_at,
            "url": j.url,
        } for j in tracked])
        edited = st.data_editor(
            df, hide_index=True, disabled=["id", "score", "title", "company", "site", "updated", "url"],
            column_config={
                "status": st.column_config.SelectboxColumn(options=list(db.STATUSES), required=True),
                "score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d"),
                "url": st.column_config.LinkColumn("link", display_text="open"),
                "id": None,
            },
            key="apps", alt="Applications and their status",
        )
        changed = edited[edited["status"] != df["status"]]
        if len(changed) and st.button(f"Save {len(changed)} status change(s)", icon=":material/save:"):
            for _, row in changed.iterrows():
                db.set_status(row["id"], row["status"], force=True)
            st.rerun()

    with st.expander("Archived (filtered out or below threshold)", icon=":material/inventory_2:"):
        arch = [j for j in jobs if j.status == "archived"][:300]
        st.dataframe(
            pd.DataFrame([{"score": j.score, "title": j.title, "company": j.company, "site": site_name(j.site),
                           "why": j.note} for j in arch]),
            hide_index=True, alt="Archived jobs",
            column_config={"score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d")},
        )

with tab_q:
    if not open_qs:
        st.caption("No open questions. While applying, the agent asks here when a form needs something it doesn't know.")
    for q in open_qs:
        job = db.get_job(q.job_id) if q.job_id else None
        with st.container(border=True):
            st.markdown(f"**{q.text}**" + (f"  \n:gray[{job.title} @ {job.company}]" if job else ""))
            with st.container(horizontal=True, vertical_alignment="bottom"):
                val = st.text_input("Answer", key=f"q-{q.id}")
                if st.button("Send", icon=":material/send:", key=f"qs-{q.id}") and val:
                    db.answer_question(q.id, val)  # applier saves it to answers.yaml
                    st.rerun()

with tab_settings:
    if screenshot:
        st.caption("Settings are hidden in screenshot mode.")
    else:
        c1, c2 = st.columns(2)
        for col, path, label in [(c1, config.prefs_path(), "preferences.yaml"), (c2, config.answers_path(), "answers.yaml")]:
            with col:
                st.subheader(label, icon=":material/description:")
                if not path.exists():
                    st.warning("Missing. Run `job-agent init`.")
                    continue
                text = st.text_area(label, path.read_text(), height=520, key=f"ed-{label}",
                                    label_visibility="collapsed")
                if st.button(f"Save {label}", icon=":material/save:"):
                    try:
                        data = yaml.safe_load(text) or {}
                        if label == "preferences.yaml":
                            config.Settings.model_validate(data)
                        path.write_text(text)
                        st.success("Saved", icon=":material/check:")
                    except Exception as e:  # noqa: BLE001
                        st.error(f"Not saved: {e}")
