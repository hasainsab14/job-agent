"""job-agent CLI: init | search | apply | login | ui | status | schedule."""
from __future__ import annotations

import argparse
import logging
import plistlib
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from . import config, db

PLIST_LABEL = "com.jobagent.search"


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "urllib3", "JobSpy"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # LiteLLM logs full tracebacks for errors we already handle; keep only our own messages.
    for noisy in ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy", "litellm"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)


def cmd_init(_: argparse.Namespace) -> None:
    created = config.init_files()
    db.init_db()
    for c in created:
        print(f"created {c}")
    resume = config.load_settings().resume_file()
    print("\nNext steps:")
    print(f"  1. Put your Groq key in {config.home() / '.env'}")
    print(f"  2. Copy your resume PDF to {resume}")
    print(f"  3. Edit {config.prefs_path()} and {config.answers_path()}")
    print("  4. job-agent login linkedin   (and naukri, indeed…)")
    print("  5. job-agent search --dry-run, then job-agent search")


def cmd_search(a: argparse.Namespace) -> None:
    from .graph import start_run
    from .runlock import hold, tracking

    with hold("search"), tracking("search"):
        run_id, state = start_run(dry_run=a.dry_run)
    print(f"\nrun {run_id}")
    print(f"  new jobs after filters : {len(state.get('new_job_ids', []))}")
    if not a.dry_run:
        print(f"  matches ≥ threshold     : {len(state.get('match_ids', []))}")
        print(f"  drafts awaiting review  : {len(state.get('draft_ids', []))}")
    for e in state.get("errors", [])[:10]:
        print(f"  ! {e}")
    if state.get("draft_ids"):
        print("\nReview them in the dashboard: job-agent ui")


def cmd_apply(_: argparse.Namespace) -> None:
    from .graph import apply_approved
    from .runlock import hold, tracking

    with hold("apply"), tracking("apply"):
        res = apply_approved()
    if not res:
        print("No approved jobs to apply to.")
    for jid, status in res.items():
        j = db.get_job(jid)
        print(f"  {status:15} {j.title if j else jid} @ {j.company if j else ''}")


def cmd_login(a: argparse.Namespace) -> None:
    from .apply.browser import login

    login(a.site)


def cmd_ui(_: argparse.Namespace) -> None:
    app = config.home() / "app.py"
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(app)], check=False)


def cmd_status(_: argparse.Namespace) -> None:
    db.init_db()
    with db.session() as s:
        from sqlalchemy import func
        from sqlmodel import select

        rows = s.exec(select(db.Job.status, func.count()).group_by(db.Job.status)).all()
    for status, n in sorted(rows):
        print(f"  {status:15} {n}")
    toks = db.tokens_since(db.now() - timedelta(hours=24))
    print("tokens (24h): " + (", ".join(f"{m}={t:,}" for m, t in toks.items()) or "0"))


def cmd_schedule(a: argparse.Namespace) -> None:
    uv = shutil.which("uv") or "uv"
    log = config.logs_dir() / "launchd.log"
    plist = {
        "Label": PLIST_LABEL,
        "ProgramArguments": [uv, "run", "--project", str(config.home()), "job-agent", "search"],
        "StartCalendarInterval": {"Hour": a.hour, "Minute": a.minute},
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
        "WorkingDirectory": str(config.home()),
    }
    target = Path.home() / "Library" / "LaunchAgents" / f"{PLIST_LABEL}.plist"
    if not a.install:
        print(plistlib.dumps(plist).decode())
        print(f"Re-run with --install to write {target} and load it.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(plist))
    subprocess.run(["launchctl", "unload", str(target)], check=False, capture_output=True)
    subprocess.run(["launchctl", "load", str(target)], check=True)
    print(f"Installed daily search at {a.hour:02d}:{a.minute:02d} → {target}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="job-agent")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create data/ config files").set_defaults(fn=cmd_init)
    sp = sub.add_parser("search", help="search, score and draft (pauses for review)")
    sp.add_argument("--dry-run", action="store_true", help="search + filter only, no LLM")
    sp.set_defaults(fn=cmd_search)
    sub.add_parser("apply", help="fill forms for approved jobs (you click Submit)").set_defaults(fn=cmd_apply)
    lp = sub.add_parser("login", help="log in to a site once in the agent's browser")
    lp.add_argument("site", choices=["linkedin", "naukri", "indeed", "glassdoor"])
    lp.set_defaults(fn=cmd_login)
    sub.add_parser("ui", help="open the Streamlit dashboard").set_defaults(fn=cmd_ui)
    sub.add_parser("status", help="counts by status + token usage").set_defaults(fn=cmd_status)
    sc = sub.add_parser("schedule", help="macOS launchd daily search")
    sc.add_argument("--hour", type=int, default=9)
    sc.add_argument("--minute", type=int, default=0)
    sc.add_argument("--install", action="store_true")
    sc.set_defaults(fn=cmd_schedule)

    a = p.parse_args(argv)
    _setup_logging(a.verbose)
    from .llm import ConfigError
    from .runlock import AlreadyRunning

    try:
        a.fn(a)
    except ConfigError as e:
        raise SystemExit(f"\n✗ LLM configuration problem: {e}")
    except FileNotFoundError as e:
        raise SystemExit(f"\n✗ {e}")
    except AlreadyRunning as e:
        raise SystemExit(f"\n✗ {e}")


if __name__ == "__main__":
    main()
