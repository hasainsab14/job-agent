import pytest

from job_agent import db


def add(job_id="j1", status="new", site="linkedin"):
    with db.session() as s:
        s.add(db.Job(id=job_id, site=site, title="T", url="https://x", status=status))
        s.commit()


def test_status_transitions():
    add()
    db.set_status("j1", "pending_review")
    db.set_status("j1", "approved")
    with pytest.raises(db.InvalidTransition):
        db.set_status("j1", "offer")
    db.set_status("j1", "offer", force=True)
    assert db.get_job("j1").status == "offer"
    with pytest.raises(db.InvalidTransition):
        db.set_status("j1", "bogus", force=True)


def test_tokens_and_caps():
    db.record_llm_call("r", "matcher", "m1", 100, 10)
    db.record_llm_call("r", "writer", "m1", 50, 5)
    assert db.tokens_since(db.now().replace(year=2000)) == {"m1": 165}
    add("a", "applied"); add("b", "ready_to_submit"); add("c", "approved"); add("d", "applied", site="naukri")
    assert db.count_site_applications_since("linkedin", db.now().replace(year=2000)) == 2


def test_questions():
    qid = db.ask_question("j1", "Visa?")
    assert [q.text for q in db.open_questions()] == ["Visa?"]
    db.answer_question(qid, "No")
    assert db.open_questions() == []


def test_runlock_blocks_second_run():
    import os

    from job_agent import runlock
    with runlock.hold("search"), runlock.tracking("search"):
        assert runlock.running_pid("search") == os.getpid()
        runlock.set_progress("Scoring job 1 of 2")
        assert runlock.progress("search") == "Scoring job 1 of 2"
        with pytest.raises(runlock.AlreadyRunning):
            with runlock.hold("search"):
                pass
    assert runlock.running_pid("search") is None and runlock.progress("search") is None
