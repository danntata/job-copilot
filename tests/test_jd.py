"""Tailoring to the job description: skills the owner vouches for, counts left out, keyword match."""

import docx
import pytest

from copilot import cv, db, mcp_server
from test_cv import master, texts  # noqa: F401  (fixture)
from test_queue import add, con  # noqa: F401  (fixture)

JD = ("You will run Microsoft Sentinel and KQL daily. Threat hunting and log onboarding are key. "
      "Needs CISSP, 10 years of experience, Arabic. Splunk and AWS are a plus.")
PLATFORMS = ["Microsoft Sentinel", "KQL"]
CLEAN = {"p14": "Deployed rules."}     # p14 is "Deployed 2,100+ rules."


def build(m, tmp_path, jd=JD, hide=False, **plan):
    out = tmp_path / "o.docx"
    cv.build(m, plan, out, banned_source=jd, hide_volume=hide)
    return texts(out)


def test_platforms_get_their_own_line_after_skills(master, tmp_path):  # noqa: F811
    out = build(master, tmp_path, platforms=[*PLATFORMS, "Splunk"])
    assert out[-1] == "Additional platforms and methods (evaluation and lab use): Microsoft Sentinel, KQL"   # Splunk is in the master
    p = docx.Document(tmp_path / "o.docx").paragraphs[-1]
    assert p.runs[0].bold and not p.runs[1].bold


def test_no_platforms_means_no_line(master, tmp_path):  # noqa: F811
    assert build(master, tmp_path, platforms=["Splunk"]) == texts(master)


def test_soft_skills_from_the_posting_join_the_leadership_line_only(master, tmp_path):  # noqa: F811
    soft = "Leadership and professional skills: Threat hunting, Team leadership, Stakeholder management"
    assert build(master, tmp_path, edits={"p22": soft}, concepts=["Threat hunting"])[22] == soft
    for bad in ({"edits": {"p22": soft}},
                {"edits": {"p21": "Cloud: AWS (IAM, WAF), Terraform, Docker, Threat hunting"}, "concepts": ["Threat hunting"]},
                {"edits": {"p22": "Leadership and professional skills: Threat hunting"}, "concepts": ["Threat hunting"]}):
        with pytest.raises(cv.PlanError):
            build(master, tmp_path, **bad)


def test_concepts_allowed_in_competencies_only_when_declared(master, tmp_path):  # noqa: F811
    edit = {"p5": "Threat hunting  •  Cloud security (AWS)  •  Incident response  •  Technical leadership"}
    assert build(master, tmp_path, edits=edit, concepts=["Threat hunting"])[5].startswith("Threat hunting")
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits=edit)


def test_platform_in_profile_must_be_described_as_exposure(master, tmp_path):  # noqa: F811
    good = "Engineer, 8+ years on Splunk; working knowledge of Sentinel."
    assert build(master, tmp_path, edits={"p3": good}, platforms=PLATFORMS)[3] == good
    with pytest.raises(cv.PlanError, match="working knowledge"):
        build(master, tmp_path, edits={"p3": "Engineer with 8+ years running Microsoft Sentinel on AWS."}, platforms=PLATFORMS)


def test_platform_never_enters_an_employers_history(master, tmp_path):  # noqa: F811
    with pytest.raises(cv.PlanError, match="platforms"):
        build(master, tmp_path, edits={"p16": "Hardened AWS with MFA and Sentinel."}, platforms=PLATFORMS)


@pytest.mark.parametrize("claim", ["CISSP", "10 years of experience", "Arabic", "Kubernetes", "", "x" * 80])
def test_claims_that_are_refused(master, tmp_path, claim):  # noqa: F811
    for key in ("platforms", "concepts"):
        with pytest.raises(cv.PlanError):
            build(master, tmp_path, **{key: [claim]})


def test_headline_follows_the_job_but_not_credentials(master, tmp_path):  # noqa: F811
    assert build(master, tmp_path, edits={"p1": "Platform Engineer | Threat hunting"}, concepts=["Threat hunting"])[1].endswith("hunting")
    for bad in ("Principal Wizard", "Platform Engineer | CISSP", "Platform Engineer | 20 years"):
        with pytest.raises(cv.PlanError):
            build(master, tmp_path, edits={"p1": bad})


def test_volume_counts_must_go_but_results_stay(master, tmp_path):  # noqa: F811
    with pytest.raises(cv.PlanError, match="p14"):
        build(master, tmp_path, hide=True)
    assert "Deployed rules." in build(master, tmp_path, hide=True, edits=CLEAN)
    with pytest.raises(cv.PlanError, match="18"):
        build(master, tmp_path, hide=True, edits={**CLEAN, "p13": "Cut response time with Splunk."})
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, hide=True, edits={"p14": "Deployed 3,000 rules."})


@pytest.mark.parametrize("text,hit", [
    ("triaging more than 80 million alerts", True), ("32,000+ findings in X", True), ("2,100+ detection rules", True),
    ("across 13 assets", True), ("delivered 18 projects", True), ("a 25-playbook response library", True), ("by 94% and from 81% to 96%", False), ("one hour to 18 minutes", False),
    ("ISO/IEC 27001 audits", False), ("SLAs (72 hours critical, 7 days high)", False), ("8+ years", False),
    ("fell to 18 minutes across incidents", False)])
def test_what_counts_as_volume(text, hit):
    assert bool(cv.volume_counts(text)) is hit


def test_third_party_is_not_a_number(master, tmp_path):  # noqa: F811
    text = "Ran third-party audits."
    assert text in build(master, tmp_path, jd="third-party audits", edits={"p19": text})


def test_coverage():
    c = cv.coverage("Runs SIEMs and zero-trust networks, CI/CD", ["SIEM", "Zero Trust", "CI/CD", "KQL", "siem"])
    assert c["missing"] == ["KQL"] and c["percent"] == 75


def test_end_to_end_scores_and_records(con, master, tmp_path, monkeypatch):  # noqa: F811
    con.execute("INSERT INTO masters(id, label, file_path, rm_resume_id, is_fallback) VALUES (1,'M','master.docx','x',1)")
    con.commit()

    def fake_pdf(src):
        pdf = src.parent / (src.stem + ".pdf")
        pdf.write_bytes(b"%PDF")
        return pdf, 1
    monkeypatch.setattr(cv, "to_pdf", fake_pdf)
    monkeypatch.setattr(cv, "page_count", lambda p: 1)
    jid = add(con, "SOC Engineer", status="queued")
    db.update_job(con, jid, {"description": JD})
    kw = ["Microsoft Sentinel", "KQL", "threat hunting", "Splunk", "AWS", "CISSP"]
    with pytest.raises(cv.PlanError, match="keywords"):
        mcp_server.build_tailored_cv(jid, CLEAN)
    with pytest.raises(cv.PlanError, match="Fortinet"):
        mcp_server.build_tailored_cv(jid, CLEAN, keywords=[*kw, "Fortinet"])
    r = mcp_server.build_tailored_cv(jid, CLEAN, platforms=PLATFORMS, keywords=kw)
    assert r["match_after"] > r["match_before"] and r["missing"] == ["threat hunting", "CISSP"]
    ats = db.get_job(con, jid)["ats"]
    assert ats["added"] == PLATFORMS and ats["after"] == r["match_after"]

    db.set_settings(con, {"claim_jd_skills": False})
    with pytest.raises(cv.PlanError, match="Settings"):
        mcp_server.build_tailored_cv(jid, CLEAN, platforms=PLATFORMS, keywords=kw)
    db.update_job(con, jid, {"description": ""})
    with pytest.raises(ValueError, match="posting"):
        mcp_server.build_tailored_cv(jid, CLEAN, keywords=kw)


def test_search_only_looks_back_the_posting_age_setting(con):  # noqa: F811
    from datetime import datetime, timedelta, timezone
    mcp_server.finish_run(mcp_server.start_run("manual")["run_id"], {})
    age = datetime.now(timezone.utc) - datetime.fromisoformat(mcp_server.get_run_context()["since"])
    assert timedelta(days=1, hours=23) < age < timedelta(days=2, minutes=1)
    db.set_settings(con, {"max_posting_age_days": 5})
    age = datetime.now(timezone.utc) - datetime.fromisoformat(mcp_server.get_run_context()["since"])
    assert timedelta(days=4, hours=23) < age < timedelta(days=5, minutes=1)
