"""Reading application forms and checking answers. Saved samples only; no network."""

import json
from pathlib import Path

import httpx
import pytest

from copilot import forms

FIX = Path(__file__).parent / "fixtures" / "forms"
GH = json.loads((FIX / "greenhouse.json").read_text(encoding="utf-8"))
ASHBY = json.loads((FIX / "ashby.json").read_text(encoding="utf-8"))
LEVER = (FIX / "lever.html").read_text(encoding="utf-8")


def client(seen=None):
    def handler(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        host = request.url.host
        if host == "boards-api.greenhouse.io":
            return httpx.Response(200, json=GH)
        if host == "jobs.ashbyhq.com":
            return httpx.Response(200, json=ASHBY)
        if host == "jobs.lever.co":
            return httpx.Response(200, text=LEVER, headers={"content-type": "text/html"})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------------ postings

@pytest.mark.parametrize("url, system, slug, pid, page", [
    ("https://jobs.ashbyhq.com/supabase/13478d3f-0093-458f-9f84-af71e66db03f", "ashby", "supabase",
     "13478d3f-0093-458f-9f84-af71e66db03f", "https://jobs.ashbyhq.com/supabase/13478d3f-0093-458f-9f84-af71e66db03f/application"),
    ("https://jobs.ashbyhq.com/supabase/13478d3f-0093-458f-9f84-af71e66db03f/application", "ashby", "supabase",
     "13478d3f-0093-458f-9f84-af71e66db03f", "https://jobs.ashbyhq.com/supabase/13478d3f-0093-458f-9f84-af71e66db03f/application"),
    ("https://job-boards.greenhouse.io/openzeppelin/jobs/4254142003", "greenhouse", "openzeppelin", "4254142003",
     "https://job-boards.greenhouse.io/embed/job_app?for=openzeppelin&token=4254142003"),
    ("https://boards.greenhouse.io/discord/jobs/12", "greenhouse", "discord", "12",
     "https://job-boards.greenhouse.io/embed/job_app?for=discord&token=12"),
    ("https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply", "lever", "palantir",
     "6ed76ce8-4156-4b60-b120-403538bd66cd", "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"),
    ("https://apply.workable.com/huggingface/j/81B46579FE/", "workable", "huggingface", "81B46579FE",
     "https://apply.workable.com/huggingface/j/81B46579FE/apply/"),
    ("https://jobs.smartrecruiters.com/acme/744000164793960-senior-engineer", "smartrecruiters", "acme",
     "744000164793960", "https://jobs.smartrecruiters.com/acme/744000164793960-senior-engineer"),
])
def test_posting_ref(url, system, slug, pid, page):
    r = forms.posting_ref(url)
    assert (r["system"], r["slug"], r["id"], r["apply_page"]) == (system, slug, pid, page)


def test_greenhouse_on_a_company_site_needs_the_board_name():
    url = "https://openzeppelin.com/careers/opening/?gh_jid=4254142003"
    assert forms.posting_ref(url) is None
    assert forms.posting_ref(url, slug_hint="openzeppelin")["id"] == "4254142003"


@pytest.mark.parametrize("url", ["https://www.qnb.com/careers/1", "", "https://jobs.lever.co/../x/apply",
                                 "https://jobs.ashbyhq.com/acme", "javascript:alert(1)"])
def test_unknown_or_bad_links(url):
    assert forms.posting_ref(url) is None


# --------------------------------------------------------------------- forms

def by_label(form, text):
    return next(f for f in form["fields"] if text.lower() in f["label"].lower())


def test_greenhouse_form():
    seen = []
    form = forms.read_form(client(seen), forms.posting_ref("https://job-boards.greenhouse.io/openzeppelin/jobs/4254142003"))
    assert str(seen[0].url) == "https://boards-api.greenhouse.io/v1/boards/openzeppelin/jobs/4254142003?questions=true"
    assert form["system"] == "greenhouse" and len(form["signature"]) == 16
    first = by_label(form, "First Name")
    assert (first["key"], first["type"], first["required"], first["kind"]) == ("first_name", "text", True, "standard")
    cv = by_label(form, "Resume/CV")
    assert (cv["key"], cv["type"], cv["kind"]) == ("resume", "file", "standard")
    visa = by_label(form, "visa sponsorship")
    assert (visa["type"], visa["options"], visa["kind"]) == ("select", ["Yes", "No"], "custom")
    assert by_label(form, "smart contract security")["type"] == "textarea"
    assert not any(f["type"] == "hidden" or f["key"] in ("latitude", "longitude") for f in form["fields"])


def test_ashby_form():
    seen = []
    ref = forms.posting_ref("https://jobs.ashbyhq.com/supabase/13478d3f-0093-458f-9f84-af71e66db03f")
    form = forms.read_form(client(seen), ref)
    body = json.loads(seen[0].content)
    assert body["variables"] == {"organizationHostedJobsPageName": "supabase",
                                 "jobPostingId": "13478d3f-0093-458f-9f84-af71e66db03f"}
    assert (by_label(form, "Name")["key"], by_label(form, "Name")["kind"]) == ("_systemfield_name", "standard")
    assert by_label(form, "Resume")["type"] == "file"
    assert by_label(form, "over the age of 18")["type"] == "yesno"
    assert by_label(form, "async")["type"] == "textarea" and by_label(form, "async")["required"] is True
    assert by_label(form, "Twitter")["required"] is False


def test_lever_form():
    form = forms.read_form(client(), forms.posting_ref("https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd"))
    assert form["captcha"] is True
    assert (by_label(form, "Full name")["key"], by_label(form, "Full name")["required"]) == ("name", True)
    assert by_label(form, "Phone")["required"] is False
    assert (by_label(form, "Resume")["type"], by_label(form, "Resume")["key"]) == ("file", "resume")
    assert by_label(form, "LinkedIn URL")["key"] == "urls[LinkedIn]"
    auth = by_label(form, "legally authorized")
    assert auth["type"] == "select" and auth["options"] == ["Yes", "No"] and auth["required"] is True
    assert auth["key"].startswith("cards[") and auth["key"].endswith("][field0]")
    langs = by_label(form, "Language Skill")
    assert langs["type"] == "multiselect" and langs["options"][:2] == ["English (ENG)", "Spanish (SPA)"]
    notetaker = by_label(form, "AI no")
    assert notetaker["kind"] == "consent"


def test_other_systems_need_the_browser():
    with pytest.raises(forms.FormError, match="browser"):
        forms.read_form(client(), forms.posting_ref("https://apply.workable.com/huggingface/j/81B46579FE/"))


def test_errors_are_plain():
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(forms.FormError, match="not found"):
        forms.read_form(bad, forms.posting_ref("https://job-boards.greenhouse.io/x/jobs/1"))


# ------------------------------------------------------------------- answers

SELECT = {"key": "q1", "label": "Do you require visa sponsorship?", "type": "select", "options": ["Yes", "No"],
          "required": True, "kind": "custom"}


def test_normalise_question():
    a = forms.normalise_question("Will you now, or in the future, require visa sponsorship?")
    b = forms.normalise_question("will you now or in the future require VISA sponsorship")
    assert a == b


def test_valid_answer():
    assert forms.valid_answer(SELECT, "yes") == "Yes"
    assert forms.valid_answer(SELECT, "Maybe") is None
    assert forms.valid_answer(SELECT, "No, I don't need sponsorship.") == "No"
    multi = dict(SELECT, type="multiselect", options=["English", "Arabic", "French"])
    assert forms.valid_answer(multi, ["english", "Arabic"]) == ["English", "Arabic"]
    assert forms.valid_answer(multi, ["German"]) is None
    yn = dict(SELECT, type="yesno", options=[])
    assert forms.valid_answer(yn, "Yes, I am.") == "Yes"
    text = dict(SELECT, type="text", options=[])
    assert forms.valid_answer(text, "  Doha  ") == "Doha" and forms.valid_answer(text, "  ") is None


def test_bank_match():
    bank = [{"id": 4, "question": "Will you now or in the future require visa sponsorship?", "answer": "No",
             "status": "approved"},
            {"id": 9, "question": "Do you require visa sponsorship?", "answer": "Not sure", "status": "approved"},
            {"id": 5, "question": "Do you require visa sponsorship", "answer": "No", "status": "needs_review"}]
    assert forms.bank_match(SELECT, bank) is None          # only a review-pending match is valid
    bank[1]["answer"] = "no"
    assert forms.bank_match(SELECT, bank) == ("No", 9)


def test_demographic_default():
    f = {"key": "g", "label": "Gender", "type": "select", "kind": "demographic", "required": False,
         "options": ["Male", "Female", "Decline to self-identify"]}
    assert forms.demographic_default(f) == "Decline to self-identify"
    assert forms.demographic_default(dict(f, options=["Male", "Female"])) is None


def test_signature_problems_and_hash():
    fields = [dict(SELECT, answer="", check=False),
              {"key": "resume", "label": "Resume", "type": "file", "required": True, "kind": "standard",
               "options": [], "answer": "cv", "check": False},
              {"key": "c", "label": "I agree to the privacy notice", "type": "checkbox", "required": True,
               "kind": "consent", "options": [], "answer": "", "check": True}]
    form = {"fields": fields}
    assert forms.problems(form) == ["Answer: Do you require visa sponsorship?",
                                    "Answer: I agree to the privacy notice"]
    fields[0]["answer"], fields[2]["answer"] = "No", "Yes"
    assert forms.problems(form) == ["Check: I agree to the privacy notice"]
    fields[2]["check"] = False
    assert forms.problems(form) == []
    h = forms.approval_hash(form, "cv.pdf", "cover.pdf")
    assert h == forms.approval_hash(form, "cv.pdf", "cover.pdf") != forms.approval_hash(form, "cv2.pdf", "cover.pdf")
    sig = forms.signature(fields)
    fields[0]["answer"] = "Yes"
    assert forms.signature(fields) == sig                   # answers don't change the form's shape
    fields[0]["options"] = ["Yes", "No", "Other"]
    assert forms.signature(fields) != sig
