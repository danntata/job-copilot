"""Reading the five public job systems: addresses, slugs, filters and postings. No network."""

import json

import httpx
import pytest

from copilot import ats


# ------------------------------------------------------------------ addresses

@pytest.mark.parametrize("line, system, slug, region", [
    ("https://jobs.ashbyhq.com/supabase", "ashby", "supabase", ""),
    ("jobs.ashbyhq.com/supabase/a0b46de3-5617", "ashby", "supabase", ""),
    ("https://job-boards.greenhouse.io/openzeppelin", "greenhouse", "openzeppelin", ""),
    ("boards.greenhouse.io/discord/jobs/123", "greenhouse", "discord", ""),
    ("https://boards.greenhouse.io/embed/job_board?for=acme", "greenhouse", "acme", ""),
    ("https://jobs.lever.co/palantir", "lever", "palantir", ""),
    ("https://jobs.eu.lever.co/mistral", "lever", "mistral", "eu"),
    ("https://apply.workable.com/huggingface/", "workable", "huggingface", ""),
    ("https://jobs.smartrecruiters.com/BoschGroup", "smartrecruiters", "BoschGroup", ""),
    ("careers.smartrecruiters.com/Visa", "smartrecruiters", "Visa", ""),
])
def test_board_addresses_are_recognised(line, system, slug, region):
    p = ats.parse_line(line)
    assert (p["ats"], p["slug"], p["region"]) == (system, slug, region)
    assert p["careers_url"] == ats.board_url(system, slug, region)


def test_other_address_is_a_careers_page():
    p = ats.parse_line("  careers.qatarairways.com/global/SearchJobs  ")
    assert p["ats"] == "" and p["careers_url"] == "https://careers.qatarairways.com/global/SearchJobs"
    assert p["company"] == "Qatarairways"


def test_workable_job_link_is_not_a_board():
    p = ats.parse_line("https://apply.workable.com/j/81B46579FE")
    assert p["ats"] == "" and p["careers_url"].endswith("/j/81B46579FE")


def test_a_name_is_a_name():
    assert ats.parse_line("  Arab Solutions WLL ") == {
        "company": "Arab Solutions WLL", "ats": "", "slug": "", "region": "", "careers_url": ""}


@pytest.mark.parametrize("slug", ["", "../x", "a b", "a/b", "x" * 101, "-lead", "a?b"])
def test_bad_slugs_are_refused(slug):
    assert not ats.valid_slug(slug)


def test_bad_slug_in_an_address_is_not_used():
    assert ats.parse_line("https://jobs.lever.co/%2e%2e")["ats"] == ""


def test_slug_candidates():
    assert ats.slug_candidates("Arab Solutions WLL") == ["arabsolutions", "arab-solutions"]
    assert ats.slug_candidates("Supabase") == ["supabase"]
    assert ats.slug_candidates("Circle (circle.so)") == ["circle"]
    assert ats.slug_candidates("Qatar Islamic Bank (QIB) Q.P.S.C.") == ["qatarislamicbank", "qatar-islamic-bank"]


# ------------------------------------------------------------------- filters

def test_titles_match_whole_words_and_phrases():
    kw = ["Security Engineer", "GRC"]
    assert ats.title_matches("Senior Security Engineer, Cloud", kw)
    assert ats.title_matches("grc analyst", kw)
    assert not ats.title_matches("Security Engineering Manager", ["Security Engineer"])
    assert ats.title_matches("Detection & Response Lead", ats.BUILT_IN_TERMS)
    assert not ats.title_matches("Insecurity Researcher", ["security"])
    assert not ats.title_matches("Account Executive", ats.BUILT_IN_TERMS)


@pytest.mark.parametrize("location, mode, hint, keep", [
    ("Doha, Qatar", "onsite", "", True),
    ("Lusail", "", "QA", True),
    ("Dubai, UAE", "onsite", "", False),
    ("Remote, AMER", "remote", "", False),
    ("Remote - US", "remote", "", False),
    ("Remote", "remote", "US", False),
    ("Remote - Worldwide", "remote", "", True),
    ("EMEA Remote", "remote", "", True),
    ("Remote", "remote", "", True),
    ("Poland, Remote, Poland", "remote", "pl", True),
    ("Remote (Americas or EMEA)", "remote", "", True),
])
def test_location_fits(location, mode, hint, keep):
    assert ats.location_fits({"location": location, "work_mode": mode, "country_hint": hint}) is keep


@pytest.mark.parametrize("location, mode, hint, keep", [
    ("Doha, Qatar", "onsite", "", True),
    ("Doha, Qatar", "hybrid", "", True),
    ("Lusail", "onsite", "QA", True),
    ("Riyadh, Saudi Arabia", "onsite", "SA", False),
    ("London, UK", "hybrid", "GB", False),
    ("Remote - Qatar", "remote", "QA", True),
    ("Remote", "remote", "", True),
    ("Fully Remote", "remote", "", True),
    ("Remote - Worldwide", "remote", "", True),
    ("EMEA Remote", "remote", "", True),
    ("Remote (Americas or EMEA)", "remote", "", True),
    ("Remote - US", "remote", "", False),
    ("Remote", "remote", "US", False),
    ("Remote - United Kingdom", "remote", "", False),
    ("Poland, Remote, Poland", "remote", "pl", False),
    ("Remote, Europe", "remote", "", False),
    ("Dubai, UAE", "remote", "AE", False),
])
def test_location_fits_remote_only(location, mode, hint, keep):
    job = {"location": location, "work_mode": mode, "country_hint": hint}
    assert ats.location_fits(job, remote_only=True) is keep


# ------------------------------------------------------------- the five APIs

ASHBY = {"jobs": [{
    "title": "Security Engineer", "location": "Remote", "secondaryLocations": [{"location": "EMEA"}],
    "isRemote": True, "workplaceType": "Remote", "publishedAt": "2026-11-10T16:33:17.148+00:00",
    "jobUrl": "https://jobs.ashbyhq.com/acme/1", "applyUrl": "https://jobs.ashbyhq.com/acme/1/application",
    "descriptionPlain": "Protect our platform.\nWork with SOC 2.",
    "address": {"postalAddress": {"addressCountry": ""}}}]}
GREENHOUSE = {"jobs": [{
    "title": "GRC Analyst ", "location": {"name": "Remote - Worldwide"},
    "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/2", "first_published": "2026-11-01T10:00:00-04:00",
    "content": "&lt;p&gt;Run &lt;strong&gt;ISO 27001&lt;/strong&gt;.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Audits&lt;/li&gt;&lt;/ul&gt;"}]}
LEVER = [{
    "text": "Cloud Security Engineer", "categories": {"location": "Doha, Qatar", "allLocations": ["Doha, Qatar"]},
    "country": "QA", "workplaceType": "onsite", "createdAt": 1786469891368,
    "hostedUrl": "https://jobs.lever.co/acme/3", "applyUrl": "https://jobs.lever.co/acme/3/apply",
    "descriptionPlain": "Intro.", "lists": [{"text": "What you'll do", "content": "<li>Harden AWS</li><li>Run IAM</li>"}],
    "additionalPlain": "Benefits."}]
WORKABLE = {"name": "Acme", "jobs": [{
    "title": "SOC Analyst", "telecommuting": True, "country": "France", "city": "Paris", "state": "",
    "locations": [{"country": "France", "city": "Paris"}], "url": "https://apply.workable.com/j/AB",
    "application_url": "https://apply.workable.com/j/AB/apply", "published_on": "2026-11-29",
    "description": "<p>Monitor alerts.</p>", "requirements": "<p>SIEM.</p>"}]}
SR_LIST = {"offset": 0, "limit": 100, "totalFound": 1, "content": [{
    "id": "744", "name": "IAM Engineer", "releasedDate": "2026-12-02T13:23:09.172Z",
    "location": {"city": "Doha", "country": "qa", "remote": False, "hybrid": True, "fullLocation": "Doha, Qatar"}}]}
SR_ONE = {"id": "744", "name": "IAM Engineer", "postingUrl": "https://jobs.smartrecruiters.com/acme/744-iam",
          "applyUrl": "https://jobs.smartrecruiters.com/acme/744-iam?oga=true",
          "location": SR_LIST["content"][0]["location"], "releasedDate": "2026-12-02T13:23:09.172Z",
          "jobAd": {"sections": {"jobDescription": {"title": "Job Description", "text": "<p>Own Okta.</p>"},
                                 "qualifications": {"title": "Qualifications", "text": "<ul><li>CISSP</li></ul>"}}}}

ANSWERS = {
    "api.ashbyhq.com": ASHBY, "boards-api.greenhouse.io": GREENHOUSE, "api.lever.co": LEVER, "api.eu.lever.co": LEVER,
    "apply.workable.com": WORKABLE, "api.smartrecruiters.com": SR_LIST,
}


def client(answers=ANSWERS, status=200, seen=None):
    def handler(request: httpx.Request):
        if seen is not None:
            seen.append(str(request.url))
        if status != 200:
            return httpx.Response(status, json={"ok": False})
        if request.url.host == "api.smartrecruiters.com" and request.url.path.endswith("/744"):
            return httpx.Response(200, json=SR_ONE)
        return httpx.Response(200, json=answers[request.url.host])
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(ats, "PAUSE", 0)


@pytest.mark.parametrize("system, title", [
    ("ashby", "Security Engineer"), ("greenhouse", "GRC Analyst"), ("lever", "Cloud Security Engineer"),
    ("workable", "SOC Analyst"), ("smartrecruiters", "IAM Engineer")])
def test_fetch_postings(system, title):
    raw = ats.fetch_postings(client(), system, "acme")
    assert [ats.title_of(system, r) for r in raw] == [title]


def test_requests_go_only_to_the_api_hosts():
    seen = []
    for system in ats.SYSTEMS:
        ats.fetch_postings(client(seen=seen), system, "acme")
    ats.fetch_postings(client(seen=seen), "lever", "acme", "eu")
    hosts = {httpx.URL(u).host for u in seen}
    assert hosts == {"api.ashbyhq.com", "boards-api.greenhouse.io", "api.lever.co", "api.eu.lever.co",
                     "apply.workable.com", "api.smartrecruiters.com"}


def test_bad_slug_is_never_requested():
    seen = []
    with pytest.raises(ats.BoardError):
        ats.fetch_postings(client(seen=seen), "ashby", "../admin")
    assert seen == []


@pytest.mark.parametrize("status, words", [(404, "not found"), (429, "429"), (500, "500")])
def test_errors_are_short_and_plain(status, words):
    with pytest.raises(ats.BoardError, match=words):
        ats.fetch_postings(client(status=status), "greenhouse", "acme")


def test_timeout_is_reported():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)
    with pytest.raises(ats.BoardError, match="timed out"):
        ats.fetch_postings(httpx.Client(transport=httpx.MockTransport(handler)), "lever", "acme")


def test_to_job_ashby():
    j = ats.to_job("ashby", ASHBY["jobs"][0], "Acme")
    assert j["title"] == "Security Engineer" and j["company"] == "Acme" and j["source"] == "ashby"
    assert j["work_mode"] == "remote" and j["country"] == "Anywhere" and j["location"] == "Remote; EMEA"
    assert j["description"] == "Protect our platform.\nWork with SOC 2."
    assert j["apply_url"].endswith("/application") and j["posted_at"].startswith("2026-11-10")


def test_to_job_greenhouse_unescapes_html():
    j = ats.to_job("greenhouse", GREENHOUSE["jobs"][0], "Acme")
    assert j["title"] == "GRC Analyst" and j["work_mode"] == "remote"
    assert "Run ISO 27001." in j["description"] and "• Audits" in j["description"]
    assert "<" not in j["description"] and "&" not in j["description"]


def test_to_job_lever_keeps_every_section():
    j = ats.to_job("lever", LEVER[0], "Acme")
    assert j["country"] == "Qatar" and j["work_mode"] == "onsite"
    for part in ("Intro.", "What you'll do", "• Harden AWS", "• Run IAM", "Benefits."):
        assert part in j["description"]
    assert j["posted_at"].startswith("2026-")


def test_to_job_workable_and_smartrecruiters():
    w = ats.to_job("workable", WORKABLE["jobs"][0], "Acme")
    assert w["work_mode"] == "remote" and "Monitor alerts." in w["description"] and "SIEM." in w["description"]
    s = ats.to_job("smartrecruiters", ats.posting_detail(client(), "smartrecruiters", "acme", SR_LIST["content"][0]), "Acme")
    assert s["country"] == "Qatar" and s["work_mode"] == "hybrid"
    assert "Own Okta." in s["description"] and "• CISSP" in s["description"]
    assert s["url"] == "https://jobs.smartrecruiters.com/acme/744-iam"


def test_samples_are_json():
    json.dumps(ANSWERS)
