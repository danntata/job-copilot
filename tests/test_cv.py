"""The CV engine, on a made-up CV laid out like a typical master."""

import docx
import pytest
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from copilot import cv


def _heading(d, text):
    p = d.add_paragraph()
    p.add_run(text).bold = True
    bdr = OxmlElement("w:pBdr")
    bdr.append(OxmlElement("w:bottom"))
    p._p.get_or_add_pPr().append(bdr)


def _bullet(d, text):
    p = d.add_paragraph(text)
    num = OxmlElement("w:numPr")
    nid = OxmlElement("w:numId")
    nid.set(qn("w:val"), "1")
    num.append(nid)
    p._p.get_or_add_pPr().append(num)


def _bold(d, text):
    d.add_paragraph().add_run(text).bold = True


def _skill(d, label, rest):
    p = d.add_paragraph()
    p.add_run(label).bold = True
    p.add_run(rest)


@pytest.fixture
def master(tmp_path):
    d = docx.Document()
    _bold(d, "ALEX MORGAN")                                                   # p0
    _bold(d, "Platform Engineer")                                             # p1
    _heading(d, "PROFILE")                                                    # p2
    d.add_paragraph("Engineer with 8+ years running Splunk on AWS.")          # p3
    _heading(d, "CORE COMPETENCIES")                                          # p4
    d.add_paragraph("Cloud security (AWS)  •  Incident response  •  Technical leadership")  # p5
    _heading(d, "CERTIFICATIONS")                                             # p6
    _bullet(d, "CISM, ISACA")                                                 # p7
    _heading(d, "PROFESSIONAL EXPERIENCE")                                    # p8
    p = d.add_paragraph()                                                     # p9
    p.add_run("Acme Bank, Lagos").bold = True
    p.add_run("\tSeptember 2022 to present")
    _bold(d, "Security Lead")                                                 # p10
    d.add_paragraph("A licensed bank.")                                       # p11
    _bold(d, "Detection")                                                     # p12
    _bullet(d, "Cut response time from one hour to 18 minutes with Splunk.")  # p13
    _bullet(d, "Deployed 2,100+ rules.")                                      # p14
    _bold(d, "Cloud")                                                         # p15
    _bullet(d, "Hardened AWS with MFA.")                                      # p16
    p = d.add_paragraph()                                                     # p17
    p.add_run("Other Co, Abuja").bold = True
    p.add_run("\t2020 to 2022")
    _bold(d, "Engineer")                                                      # p18
    _bullet(d, "Ran audits.")                                                 # p19
    _heading(d, "TECHNICAL SKILLS")                                           # p20
    _skill(d, "Cloud: ", "AWS (IAM, WAF), Terraform, Docker")                 # p21
    _skill(d, "Leadership and professional skills: ", "Team leadership, Stakeholder management")  # p22
    f = tmp_path / "master.docx"
    d.save(f)
    return f


def texts(path):
    return [p.text for p in docx.Document(path).paragraphs]


def build(master, tmp_path, jd="", **plan):
    out = tmp_path / "out.docx"
    cv.build(master, plan, out, banned_source=jd)
    return texts(out)


def test_outline_kinds(master):
    kinds = {b["id"]: b["kind"] for b in cv.outline(master)}
    assert kinds["p0"] == "locked" and kinds["p1"] == "headline" and kinds["p7"] == "locked"
    assert kinds["p3"] == "profile" and kinds["p5"] == "competencies"
    assert kinds["p9"] == "employer" and kinds["p10"] == "role" and kinds["p11"] == "locked"
    assert kinds["p12"] == "group" and kinds["p13"] == "bullet" and kinds["p21"] == "skills"
    assert kinds["p18"] == "role"


def test_empty_plan_is_identical(master, tmp_path):
    assert build(master, tmp_path) == texts(master)


def test_rewrite_keeps_formatting(master, tmp_path):
    out = build(master, tmp_path, edits={"p13": "With Splunk, cut response time from one hour to 18 minutes."})
    assert out[13].startswith("With Splunk")
    assert docx.Document(tmp_path / "out.docx").paragraphs[13]._p.pPr.numPr is not None


def test_skills_line_keeps_bold_label(master, tmp_path):
    build(master, tmp_path, edits={"p21": "Cloud: Terraform, AWS (IAM, WAF), Docker"})
    p = docx.Document(tmp_path / "out.docx").paragraphs[21]
    assert [(r.text, bool(r.bold)) for r in p.runs] == [("Cloud: ", True), ("Terraform, AWS (IAM, WAF), Docker", False)]


def test_reorder_bullets_and_groups(master, tmp_path):
    out = build(master, tmp_path, orders=[["p14", "p13"], ["p15", "p12"]])
    i = out.index("Cloud")
    assert out[i:i + 5] == ["Cloud", "Hardened AWS with MFA.", "Detection", "Deployed 2,100+ rules.",
                            "Cut response time from one hour to 18 minutes with Splunk."]
    assert out[17].startswith("Other Co")


@pytest.mark.parametrize("pid", ["p0", "p7", "p8", "p9", "p10", "p11", "p12"])
def test_facts_of_record_locked(master, tmp_path, pid):
    with pytest.raises(cv.PlanError, match="locked"):
        build(master, tmp_path, edits={pid: "Something"})


@pytest.mark.parametrize("text", [
    "Cut response time from one hour to 10 minutes with Splunk.",          # changed number
    "Cut response time from one hour to minutes with Splunk.",             # dropped number
    "Cut response time from two hours to 18 minutes with Splunk.",         # number word
    "Cut response time from one hour to 18 minutes with QRadar.",          # new tool
    "Cut response time from one hour to 18 minutes with Splunk " + "and so on " * 20,  # too long
    "",
])
def test_bad_bullet_rejected(master, tmp_path, text):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits={"p13": text})


def test_profile_number_must_be_in_profile(master, tmp_path):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits={"p3": "Engineer with 12 years running Splunk on AWS."})


def test_lowercase_job_tool_rejected(master, tmp_path):
    with pytest.raises(cv.PlanError, match="kubernetes"):
        build(master, tmp_path, jd="You will run Kubernetes daily.",
              edits={"p16": "Hardened AWS and kubernetes with MFA."})


def test_competencies_cannot_gain_new_subject(master, tmp_path):
    build(master, tmp_path, edits={"p5": "Incident response  •  Cloud security (AWS)  •  Technical leadership"})
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits={"p5": "Incident response  •  Cloud security (AWS)  •  Forensics"})


@pytest.mark.parametrize("bad", ["Cloud: AWS (IAM, WAF), Terraform, Docker, Azure", "Cloud: AWS (IAM, WAF)",
                                 "Clouds: AWS (IAM, WAF), Terraform, Docker"])
def test_skills_only_reorder(master, tmp_path, bad):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits={"p21": bad})


@pytest.mark.parametrize("order", [["p13"], ["p13", "p13"], ["p13", "p16"], ["p9", "p17"], ["p99"], ["p7"]])
def test_bad_orders(master, tmp_path, order):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, orders=[order])


def test_nothing_written_on_error(master, tmp_path):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, edits={"p0": "X"})
    assert not (tmp_path / "out.docx").exists()


def test_unknown_plan_key_and_never_mention(master, tmp_path):
    with pytest.raises(cv.PlanError):
        build(master, tmp_path, rewrite={})
    with pytest.raises(cv.PlanError, match="Splunk"):
        cv.build(master, {"edits": {"p16": "Hardened AWS and Splunk with MFA."}}, tmp_path / "o.docx",
                 never_mention=["splunk"])


def test_cover_letter_uses_master_header(master, tmp_path):
    out = tmp_path / "c.docx"
    cv.cover_letter(master, "Dear team,\n\nI am applying.\n\nKind regards,\nAlex", out)
    assert texts(out) == ["ALEX MORGAN", "Platform Engineer", "Dear team,", "I am applying.", "Kind regards,\nAlex"]
