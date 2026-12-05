"""The hidden-browser submitter, against a local test form. Needs Playwright with Chromium, so it
runs on the owner's computer (skipped in the app image)."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
import submit  # noqa: E402

PAGE = (Path(__file__).parent / "fixtures" / "forms" / "pages" / "form.html").resolve().as_uri()


def fields(**changes):
    out = [
        {"key": "first_name", "label": "First Name", "type": "text", "answer": "Sam"},
        {"key": "email", "label": "Email", "type": "text", "answer": "sam@example.com"},
        {"key": "why", "label": "Why us?", "type": "textarea", "answer": "Security at scale.\nAnd the team."},
        {"key": "sponsor", "label": "Do you require visa sponsorship?", "type": "select", "answer": "No"},
        {"key": "cards[abc][field0]", "label": "Are you legally authorised to work in Qatar?", "type": "select", "answer": "Yes"},
        {"key": "langs", "label": "Languages", "type": "multiselect", "answer": ["English", "Arabic"]},
        {"key": "heard", "label": "How did you hear about us?", "type": "select", "answer": "LinkedIn"},
        {"key": "resume", "label": "Resume", "type": "file", "answer": "cv"},
        {"key": "privacy", "label": "I agree to the privacy notice", "type": "checkbox", "answer": "Yes"},
    ]
    for f in out:
        if f["key"] in changes:
            f["answer"] = changes[f["key"]]
    return out


@pytest.fixture
def files(tmp_path):
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 test")
    return {"cv": cv}


def go(query="", files=None, tmp=None, **kw):
    seen = {"handoff": [], "submits": None}

    def handoff(job, files_, reason, fill):
        seen["handoff"].append((reason, fill))

    def before_close(page):
        try:
            seen["submits"] = page.evaluate("window.__submits")
        except Exception:
            seen["submits"] = None

    job = {"id": 1, "apply_page": PAGE + query, "fields": kw.pop("job_fields", None) or fields()}
    r = submit.run(job, files, tmp, handoff=handoff, timeout_s=4, before_close=before_close, **kw)
    return r, seen


def test_submits_once_and_keeps_the_confirmation(files, tmp_path):
    r, seen = go("", files, tmp_path / "shots")
    assert r["status"] == "submitted", r
    assert Path(r["screenshot"]).is_file() and seen["handoff"] == []


def test_dry_run_fills_and_checks_without_submitting(files):
    r, seen = go("", files, dry_run=True)
    assert r["status"] == "dry_run" and seen["submits"] == 0


@pytest.mark.parametrize("query, words", [
    ("?extra=1", "Expected salary"),
    ("?signin=1", "sign in"),
    ("?captcha=1", "CAPTCHA"),
])
def test_stops_before_submitting(files, query, words):
    r, seen = go(query, files)
    assert r["status"] == "needs_you" and words in r["note"]
    assert seen["submits"] == 0 and seen["handoff"][0][1] is True


def test_no_confirmation_is_never_sent_twice(files):
    r, seen = go("?silent=1", files)
    assert r["status"] == "unconfirmed" and "no confirmation" in r["note"]
    assert seen["submits"] == 1 and seen["handoff"][0][1] is False      # the owner's copy is left empty


def test_an_error_after_submit_hands_over_filled(files):
    r, seen = go("?invalid=1", files)
    assert r["status"] == "needs_you" and "Email is not valid" in r["note"]
    assert seen["submits"] == 1 and seen["handoff"][0][1] is True


def test_a_choice_that_no_longer_exists(files):
    r, seen = go("", files, job_fields=fields(sponsor="Maybe"))
    assert r["status"] == "needs_you" and "isn't a choice" in r["note"] and seen["submits"] == 0


def test_a_missing_file(files):
    r, seen = go("", {}, None)
    assert r["status"] == "needs_you" and "file" in r["note"] and seen["submits"] == 0


class FakeChromium:
    def __init__(self, works):
        self.works, self.tried = works, []

    def launch_persistent_context(self, folder, headless, channel=None, **kw):
        self.tried.append((channel, Path(folder).name))
        if channel not in self.works:
            raise RuntimeError(f"spawn UNKNOWN ({channel})")
        return f"context:{channel}"


class FakePW:
    def __init__(self, works):
        self.chromium = FakeChromium(works)


def test_visible_window_uses_installed_chrome_with_its_own_profile(tmp_path):
    pw = FakePW({"chrome"})
    assert submit.launch_visible(pw, tmp_path) == "context:chrome"
    assert pw.chromium.tried == [("chrome", "chrome")] and (tmp_path / "chrome").is_dir()


def test_visible_window_falls_back_to_edge_then_chromium(tmp_path):
    pw = FakePW({None})
    assert submit.launch_visible(pw, tmp_path) == "context:None"
    assert [c for c, _ in pw.chromium.tried] == ["chrome", "msedge", None]


def test_visible_window_reports_when_no_browser_starts(tmp_path):
    with pytest.raises(RuntimeError, match=r"spawn UNKNOWN \(chrome\)"):
        submit.launch_visible(FakePW(set()), tmp_path)


def test_open_for_owner_says_why_it_failed(monkeypatch):
    monkeypatch.setattr(submit, "launch_visible", lambda pw: (_ for _ in ()).throw(RuntimeError("no browser")))
    assert submit.open_for_owner({"apply_page": PAGE, "fields": []}, {}, "test") == "no browser"
    assert submit.open_for_owner({"apply_page": PAGE, "fields": []}, {}, "test") == "no browser"   # and again
