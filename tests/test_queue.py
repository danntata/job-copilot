"""Tailoring queue, run bookkeeping and file building, on an empty database."""

import pytest

from copilot import cv, db, mcp_server, web
from test_cv import master  # noqa: F401  (fixture)


@pytest.fixture
def con(tmp_path, monkeypatch):
    for name, value in {"DATA_ROOT": tmp_path, "DATA_DIR": tmp_path / "copilot-data",
                        "DB_PATH": tmp_path / "copilot-data" / "copilot.db",
                        "APPLICATIONS": tmp_path / "applications"}.items():
        monkeypatch.setattr(db, name, value)
    db.init()
    return db.connect()


def add(con, title, **fields):
    jid = db.add_job(con, {"title": title, "company": "Acme", "country": "Qatar", "description": "Needs Splunk."})["id"]
    return db.update_job(con, jid, fields)["id"] if fields else jid


def test_tailor_context_has_only_queued_jobs(con):
    q = add(con, "Queued one", status="queued")
    add(con, "Automatic one", eligibility="apply", fit_score=95)
    ctx = mcp_server.get_tailor_context()
    assert [j["id"] for j in ctx["queued_by_user"]] == [q]
    assert "build_tailored_cv" in ctx["playbook"] and "## 2. Search" not in ctx["playbook"]
    assert len(mcp_server.get_tailor_queue()["automatic"]) == 1
    assert mcp_server.get_tailor_queue(queued_only=True)["automatic"] == []


def test_tailor_runs_dont_move_the_search_cutoff(con):
    rid = mcp_server.start_run("manual")["run_id"]
    mcp_server.finish_run(rid, {})
    con.execute("UPDATE runs SET started_at='2026-01-01T00:00:00+00:00' WHERE id=?", (rid,))
    con.commit()
    mcp_server.finish_run(mcp_server.start_run("tailor")["run_id"], {"tailored": 1})
    assert mcp_server.get_run_context()["since"].startswith("2025-12-31")
    assert web.summary()["last_run"]["id"] == rid


def test_close_runs_only_in_window(con):
    old, new = mcp_server.start_run("manual")["run_id"], mcp_server.start_run("tailor")["run_id"]
    con.execute("UPDATE runs SET started_at='2026-01-01T00:00:00+00:00' WHERE id=?", (old,))
    con.commit()
    assert web.close_runs({"since": "2026-06-01", "reason": "limit"}) == {"closed": 1}
    status = dict(con.execute("SELECT id, status FROM runs").fetchall())
    assert status == {old: "running", new: "failed"}


def test_build_save_and_keep_earlier(con, master, tmp_path, monkeypatch):  # noqa: F811
    con.execute("INSERT INTO masters(id, label, file_path, rm_resume_id, is_fallback) VALUES (1,'M','master.docx','x',1)")
    con.commit()
    jid = add(con, "SOC Engineer", status="queued")
    pages = {"n": 2}

    def fake_pdf(src):
        pdf = src.parent / (src.stem + ".pdf")
        pdf.write_bytes(b"%PDF")
        return pdf, pages["n"]
    monkeypatch.setattr(cv, "to_pdf", fake_pdf)
    monkeypatch.setattr(cv, "page_count", lambda p: 2)

    assert "p13" in {p["id"] for p in mcp_server.get_cv_outline(jid)["paragraphs"]}
    db.update_job(con, jid, {"description": "Splunk, AWS, MFA, Terraform, Docker"})
    kw = {"keywords": ["Splunk", "AWS", "MFA", "Terraform", "Docker"]}
    made = mcp_server.build_tailored_cv(jid, {"p14": "Deployed rules."}, [["p14", "p13"]], **kw)
    folder = db.APPLICATIONS / db.get_job(con, jid)["folder"]
    assert sorted(p.suffix for p in folder.iterdir()) == [".docx", ".pdf"]

    mcp_server.build_tailored_cv(jid, {"p14": "Deployed rules."}, [], **kw)
    assert len(list((folder / "earlier versions").iterdir())) == 2

    pages["n"] = 3
    with pytest.raises(cv.PlanError, match="3 pages"):
        mcp_server.build_tailored_cv(jid, {"p14": "Deployed rules."}, [], **kw)
    assert (folder / made["cv_file"]).exists() and not (folder / ".building.docx").exists()

    pages["n"] = 1
    letter = mcp_server.build_cover_letter(jid, "Dear team,\n\nHello.")
    j = mcp_server.save_tailoring(jid, made["cv_file"], "Dear team", letter["cover_file"])
    assert j["status"] == "tailored" and j["cover_file"]


def test_non_word_master_is_explained(con, tmp_path):
    (tmp_path / "m.pdf").write_bytes(b"x")
    con.execute("INSERT INTO masters(id, label, file_path, rm_resume_id, is_fallback) VALUES (1,'M','m.pdf','x',1)")
    con.commit()
    with pytest.raises(ValueError, match="Resume Matcher route"):
        mcp_server.get_cv_outline(add(con, "SOC Engineer"))
