"""Dashboard smoke test: renders with data and the Approve button moves a job to approved."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from job_agent import db

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_dashboard_approve():
    with db.session() as s:
        s.add(db.Job(id="j1", site="linkedin", title="Backend Engineer", company="Acme", url="https://x",
                     status="pending_review", score=88, match={"reasons": ["Python match"], "matched_skills": ["Python"]},
                     cover_letter="Dear Hiring Team"))
        s.commit()
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    approve = next(b for b in at.button if b.key == "ap-j1")
    approve.click().run()
    assert not at.exception
    assert db.get_job("j1").status == "approved"
