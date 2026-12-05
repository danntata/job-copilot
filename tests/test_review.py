"""The application form on a job: reading, pre-filling, the owner's edits and approval."""

import json

import httpx
import pytest
from fastapi import HTTPException

from copilot import db, forms, mcp_server, review, web
from test_forms import GH
from test_queue import con  # noqa: F401  (fixture)

GH_URL = "https://job-boards.greenhouse.io/openzeppelin/jobs/4254142003"


def gh_client():
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=GH)))


def tailored_job(con, apply_url=GH_URL, title="Blockchain Security Researcher", **extra):  # noqa: F811
    jid = db.add_job(con, {"title": title, "company": "OpenZeppelin", "country": "Anywhere",
                           "work_mode": "remote", "apply_url": apply_url, "source": "greenhouse"})["id"]
    return db.update_job(con, jid, {"status": "tailored", "cv_file": "cv.pdf", "cover_file": "cover.pdf", **extra})["id"]


def bank(con, question, answer, status="approved", category="Right to work"):  # noqa: F811
    cur = con.execute("INSERT INTO answers(category, question, answer, source, status, updated_at) VALUES (?,?,?,?,?,?)",
                      (category, question, answer, "you", status, db.now()))
    con.commit()
    return cur.lastrowid


def field(job, text):
    return next(f for f in job["form"]["fields"] if text.lower() in f["label"].lower())


@pytest.fixture
def read(con, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review, "_client", gh_client)
    jid = tailored_job(con)
    bid = bank(con, "Do you require visa sponsorship from OpenZeppelin, now or in the future?", "No")
    return jid, bid


def test_reading_prefills_files_bank_answers(con, read):  # noqa: F811
    jid, bid = read
    r = mcp_server.get_application_form(jid)
    assert r["read"] is True and r["system"] == "greenhouse"
    job = db.get_job(con, jid)
    assert field(job, "Resume/CV")["answer"] == "cv" and field(job, "Cover Letter")["answer"] == "cover_letter"
    visa = field(job, "visa sponsorship")
    assert (visa["answer"], visa["source"], visa["check"]) == ("No", f"bank:{bid}", False)
    assert field(job, "First Name")["answer"] == ""
    assert "First Name" in " ".join(r["to_fill"])


def test_unreadable_links_get_prepare(con, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review, "_client", gh_client)
    jid = tailored_job(con, apply_url="https://www.qnb.com/careers/apply/1")
    r = mcp_server.get_application_form(jid)
    assert r["read"] is False and r["action"] == "prepare"
    assert db.get_job(con, jid)["form"]["fields"] == []
    wk = tailored_job(con, apply_url="https://apply.workable.com/acme/j/ABC123/", title="SOC Analyst")
    assert mcp_server.get_application_form(wk)["action"] == "browser"


def test_claude_fills_and_never_ticks_consent(con, read):  # noqa: F811
    jid, _ = read
    mcp_server.get_application_form(jid)
    job = db.get_job(con, jid)
    key = field(job, "First Name")["key"]
    how = field(job, "how did you hear")["key"]
    r = mcp_server.save_application_form(jid, [
        {"key": key, "answer": "Sam", "source": "profile"},
        {"key": how, "answer": "Linkedin", "source": "drafted"},
    ])
    job = db.get_job(con, jid)
    assert (field(job, "First Name")["answer"], field(job, "First Name")["check"]) == ("Sam", False)
    assert (field(job, "how did you hear")["answer"], field(job, "how did you hear")["check"]) == ("Linkedin", True)
    assert r["problems"]
    with pytest.raises(ValueError, match="isn't one of"):
        mcp_server.save_application_form(jid, [{"key": how, "answer": "Carrier pigeon"}])
    with pytest.raises(ValueError, match="No field"):
        mcp_server.save_application_form(jid, [{"key": "nope", "answer": "x"}])
    job["form"]["fields"].append({"key": "c1", "label": "I consent to the privacy notice", "type": "checkbox",
                                  "required": True, "kind": "consent", "options": [], "answer": "", "source": "", "check": True})
    db.update_job(con, jid, {"form": job["form"]})
    with pytest.raises(ValueError, match="owner"):
        mcp_server.save_application_form(jid, [{"key": "c1", "answer": "Yes"}])


def fill_all(con, jid):  # noqa: F811
    job = db.get_job(con, jid)
    for f in job["form"]["fields"]:
        if not f["answer"]:
            f["answer"] = f["options"][0] if f["options"] else "x"
        f["check"] = False
    db.update_job(con, jid, {"form": job["form"]})


def test_owner_edits_save_to_the_bank(con, read):  # noqa: F811
    jid, bid = read
    mcp_server.get_application_form(jid)
    visa = field(db.get_job(con, jid), "visa sponsorship")["key"]
    web.job_form_answer(jid, {"key": visa, "answer": "Yes"})
    assert con.execute("SELECT answer, source FROM answers WHERE id=?", (bid,)).fetchone()[:] == ("Yes", "you")
    country = field(db.get_job(con, jid), "country of residency")["key"]
    web.job_form_answer(jid, {"key": country, "answer": "Qatar"})
    row = con.execute("SELECT answer, status, source FROM answers WHERE question=?",
                      ("What is your country of residency?",)).fetchone()
    assert row[:] == ("Qatar", "approved", "you")
    first = field(db.get_job(con, jid), "First Name")["key"]
    before = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
    web.job_form_answer(jid, {"key": first, "answer": "Sam"})        # standard fields stay out of the bank
    assert con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == before
    with pytest.raises(HTTPException):
        web.job_form_answer(jid, {"key": visa, "answer": "Perhaps"})


def test_approval_rules(con, read):  # noqa: F811
    jid, _ = read
    mcp_server.get_application_form(jid)
    with pytest.raises(HTTPException) as e:
        web.patch_job(jid, {"status": "ready"})
    assert "Answer: First Name" in e.value.detail
    fill_all(con, jid)
    job = web.patch_job(jid, {"status": "ready"})
    assert job["status"] == "ready" and job["approved_hash"]
    key = field(job, "First Name")["key"]
    after = web.job_form_answer(jid, {"key": key, "answer": "Alex"})
    assert after["status"] == "tailored" and after["approved_hash"] == ""


def test_jobs_without_a_form_approve_as_before(con):  # noqa: F811
    jid = tailored_job(con, apply_url="https://www.qnb.com/careers/apply/1")
    assert web.patch_job(jid, {"status": "ready"})["status"] == "ready"


def test_form_is_stored_as_json(con, read):  # noqa: F811
    jid, _ = read
    mcp_server.get_application_form(jid)
    raw = con.execute("SELECT form FROM jobs WHERE id=?", (jid,)).fetchone()[0]
    assert json.loads(raw)["signature"] == forms.signature(json.loads(raw)["fields"])


# ------------------------------------------------------------- submitting

def approved_job(con, read):  # noqa: F811
    jid, _ = read
    mcp_server.get_application_form(jid)
    fill_all(con, jid)
    db.update_job(con, jid, {"folder": "2026-12-05 OpenZeppelin - Researcher"})
    web.patch_job(jid, {"status": "ready"})
    return jid


def test_submit_queue_checks_before_queueing(con, read):  # noqa: F811
    jid = approved_job(con, read)
    other = tailored_job(con, title="Second role")
    r = web.submit_queue({"ids": [jid, other]})
    assert r["queued"] == [jid] and r["refused"][0]["id"] == other
    assert db.get_job(con, jid)["submit_status"] == "queued"
    assert web.submit_status()["busy"] is True
    again = web.submit_queue({"ids": [jid]})
    assert again["queued"] == [] and "already" in again["refused"][0]["reason"]


def test_a_changed_form_goes_back_to_review(con, read, monkeypatch):  # noqa: F811
    jid = approved_job(con, read)
    changed = json.loads(json.dumps(GH))
    changed["questions"].append({"label": "Expected salary?", "required": True,
                                 "fields": [{"name": "question_1", "type": "input_text", "values": []}]})
    monkeypatch.setattr(review, "_client", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=changed))))
    r = web.submit_queue({"ids": [jid]})
    assert r["queued"] == [] and "changed" in r["refused"][0]["reason"]
    job = db.get_job(con, jid)
    assert job["status"] == "tailored" and any(f["label"] == "Expected salary?" for f in job["form"]["fields"])
    assert field(job, "visa sponsorship")["answer"]           # earlier answers kept


def test_the_helper_gets_only_approved_work_and_reports_back(con, read):  # noqa: F811
    jid = approved_job(con, read)
    web.submit_queue({"ids": [jid]})
    s = web.job_submission(jid)
    assert s["approved"] is True and s["apply_page"].startswith("https://job-boards.greenhouse.io/embed/")
    assert s["folder"] and s["cv_file"] == "cv.pdf"
    web.submit_result(jid, {"status": "submitting"})
    job = web.submit_result(jid, {"status": "submitted", "note": "Submitted", "screenshot": "x.png"})
    assert job["status"] == "applied" and job["submitted_at"] and job["follow_up_date"]
    assert any(e["event"] == "submitted by Job Copilot" for e in job["events"])
    with pytest.raises(HTTPException):
        web.submit_result(jid, {"status": "submitted"})          # only queued or running jobs take a result
    assert web.job_submission(jid)["approved"] is False


def test_needs_you_and_cancel(con, read):  # noqa: F811
    jid = approved_job(con, read)
    web.submit_queue({"ids": [jid]})
    web.submit_result(jid, {"status": "needs_you", "note": "CAPTCHA"})
    job = db.get_job(con, jid)
    assert (job["status"], job["submit_status"], job["submit_note"]) == ("ready", "needs_you", "CAPTCHA")
    web.submit_queue({"ids": [jid]})
    web.submit_cancel({"ids": [jid]})
    assert db.get_job(con, jid)["submit_status"] == ""


def test_unconfirmed_is_not_sent_again(con, read):  # noqa: F811
    jid = approved_job(con, read)
    web.submit_queue({"ids": [jid]})
    web.submit_result(jid, {"status": "unconfirmed", "note": "no confirmation"})
    assert "check your email" in web.submit_queue({"ids": [jid]})["refused"][0]["reason"]
    web.patch_job(jid, {"status": "tailored"})
    assert db.get_job(con, jid)["submit_status"] == ""


def test_owner_edits_screening_answers_per_job(con):  # noqa: F811
    jid = tailored_job(con, apply_url="mailto:hr@example.com", screening=[
        {"question": "Expected salary?", "answer": "18,000 QAR a month", "needs_review": False, "answer_id": 3}])
    j = web.patch_job(jid, {"screening": [
        {"question": "Expected salary?", "answer": "USD 120,000 a year", "needs_review": False, "answer_id": 3}]})
    assert j["screening"] == [{"question": "Expected salary?", "answer": "USD 120,000 a year",
                               "needs_review": False, "answer_id": 3}]
    for bad in ("text", [{"answer": "no question"}], [{"question": "Q", "answer": 5}], [{"question": "Q"}] * 101):
        with pytest.raises(HTTPException):
            web.patch_job(jid, {"screening": bad})
