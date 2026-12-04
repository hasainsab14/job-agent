"""Persistent Playwright browser. You log in by hand once; cookies stay in data/chromium-profile.

Uses Playwright's bundled Chromium (not your installed Google Chrome): it is the build
Playwright is tested against, so it doesn't show Chrome's "unsupported command-line flag"
warning or break when Chrome auto-updates.
"""
from __future__ import annotations

import logging
import random
import time
from contextlib import contextmanager
from typing import Iterator

from .. import config

log = logging.getLogger(__name__)

LOGIN_URLS = {
    "linkedin": "https://www.linkedin.com/login",
    "naukri": "https://www.naukri.com/nlogin/login",
    "indeed": "https://secure.indeed.com/auth",
    "glassdoor": "https://www.glassdoor.co.in/profile/login_input.htm",
}

# Cookie that only exists once you're signed in (None = can't detect; wait for you to close the window).
AUTH_COOKIES = {"linkedin": ("linkedin.com", "li_at"), "naukri": None, "indeed": None, "glassdoor": None}


def profile_dir() -> str:
    d = config.data_dir() / "chromium-profile"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


@contextmanager
def open_context(headless: bool = False) -> Iterator:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir(), headless=headless, no_viewport=True, args=["--start-maximized"],
        )
        try:
            yield ctx
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001 - already closed by the user
                pass


def is_logged_in(ctx, site: str) -> bool | None:
    spec = AUTH_COOKIES.get(site)
    if not spec:
        return None
    domain, name = spec
    return any(c["name"] == name and domain in c["domain"] for c in ctx.cookies())


def login(site: str, timeout_min: float = 15) -> None:
    url = LOGIN_URLS.get(site)
    if not url:
        raise SystemExit(f"Unknown site {site!r}. Choose from: {', '.join(LOGIN_URLS)}")
    with open_context() as ctx:
        if is_logged_in(ctx, site):
            print(f"Already logged in to {site}. Nothing to do.")
            return
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded")
        detect = AUTH_COOKIES.get(site) is not None
        print(f"Log in to {site} in the browser window (finish any verification step too).")
        print("The window closes by itself once you're logged in." if detect
              else "When you're logged in, close the browser window to save the session.")

        deadline = time.time() + timeout_min * 60
        while time.time() < deadline:
            if not [p for p in ctx.pages if not p.is_closed()]:
                break  # user closed the window
            if detect and is_logged_in(ctx, site):
                page.wait_for_timeout(3000)  # let the site finish setting cookies
                print(f"✓ Logged in to {site}. Session saved.")
                return
            time.sleep(2)

        if detect:
            ok = is_logged_in(ctx, site)
            print(f"✓ Logged in to {site}. Session saved." if ok
                  else f"✗ Not logged in to {site} yet. Run `job-agent login {site}` again and finish signing in.")
        else:
            print(f"Session for {site} saved.")


def human_delay() -> None:
    s = config.load_settings().apply
    time.sleep(random.uniform(s.min_delay_s, s.max_delay_s))
