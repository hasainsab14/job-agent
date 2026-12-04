"""Headless browser test of snapshot/fill and the never-submit guard on a fake ATS page."""
import pytest

from job_agent.apply import forms, generic
from job_agent.state import JobPosting

pw = pytest.importorskip("playwright.sync_api")

PAGE = """
<form>
  <label for=fn>First Name *</label><input id=fn required>
  <label for=em>Email</label><input id=em type=email>
  <label for=np>Notice period (days)</label><input id=np>
  <label for=cv>Resume/CV</label><input id=cv type=file>
  <label for=cl>Cover letter</label><textarea id=cl></textarea>
  <fieldset><legend>Do you require visa sponsorship?</legend>
    <label><input type=radio name=sp value=y>Yes</label><label><input type=radio name=sp value=n>No</label></fieldset>
  <label for=yr>Years of experience</label>
  <select id=yr><option>Select...</option><option>0-2</option><option>3-5</option><option>6-10</option></select>
  <label><input type=checkbox id=news> Subscribe to newsletter</label>
  <label for=q>Favourite colour</label><input id=q>
  <button type=submit>Submit application</button>
</form>
"""


@pytest.fixture
def page():
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"chromium not installed: {e}")
        pg = b.new_page()
        pg.set_content(PAGE)
        yield pg
        b.close()


def ctx(profile, tmp_path):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")
    from job_agent import config
    return forms.FillContext(job=JobPosting(id="j", site="greenhouse", title="Dev", url="https://x"),
                             profile=profile, resume_path=str(resume), cover_letter="Dear Hiring Team, hi.",
                             answers=config.load_answers(), use_llm=False, ask_human=False)


def test_fill_container(page, profile, tmp_path):
    unresolved = forms.fill_container(page, None, ctx(profile, tmp_path))
    assert page.input_value("#fn") == "Asha"
    assert page.input_value("#em") == "asha@example.com"
    assert page.input_value("#np") == "30"
    assert page.input_value("#cl").startswith("Dear Hiring Team")
    assert page.is_checked("input[name=sp][value=n]")
    assert page.eval_on_selector("#yr", "e => e.options[e.selectedIndex].text") == "6-10"
    assert page.eval_on_selector("#cv", "e => e.files.length") == 1
    assert not page.is_checked("#news")  # optional checkbox left alone
    assert [e["label"] for e in unresolved] == ["Favourite colour"]


def test_submit_is_blocked(page, profile, tmp_path):
    els = forms.snapshot(page)
    submit = next(e for e in els if e["kind"] == "button")
    assert forms.is_submit(submit)
    submitted = []
    page.on("framenavigated", lambda f: submitted.append(f.url))
    obs = generic.execute(page, generic.Action(tool="click", id=submit["id"]), els, ctx(profile, tmp_path))
    assert obs.startswith("BLOCKED") and submitted == []


def test_is_submit_allows_open_form_buttons():
    assert not forms.is_submit({"kind": "button", "label": "Apply for this job", "type": ""})
    assert not forms.is_submit({"kind": "button", "label": "Easy Apply", "type": "button"})
    assert not forms.is_submit({"kind": "button", "label": "Next", "type": "button"})
    assert forms.is_submit({"kind": "button", "label": "Apply", "type": "submit"})
    assert forms.is_submit({"kind": "button", "label": "Send application", "type": "button"})
