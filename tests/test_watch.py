"""Pasting companies into the watchlist, finding their boards and checking them. No network."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from copilot import ats, db, mcp_server, watch, web
from test_queue import con  # noqa: F401  (fixture)

POSTINGS = {"jobs": [
    {"title": "Senior Security Engineer", "location": "Remote - EMEA", "isRemote": True,
     "jobUrl": "https://jobs.ashbyhq.com/acme/1", "applyUrl": "https://jobs.ashbyhq.com/acme/1/application",
     "descriptionPlain": "Full text of the security role. " * 20, "publishedAt": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
    {"title": "Account Executive", "location": "Remote", "isRemote": True, "jobUrl": "u", "descriptionPlain": "Sales."},
    {"title": "GRC Analyst", "location": "Remote, AMER", "isRemote": True, "jobUrl": "u2", "descriptionPlain": "US only."},
    {"title": "SOC Lead", "location": "Doha, Qatar", "isRemote": False, "workplaceType": "OnSite",
     "jobUrl": "https://jobs.ashbyhq.com/acme/4", "descriptionPlain": "Lead the SOC in Doha."},
]}


def fake(boards=None, fail=None):
    """boards: {(host, slug): answer}; fail: {(host, slug): status}."""
    boards = boards or {}
    fail = fail or {}
    seen = []

    def handler(request: httpx.Request):
        parts = [p for p in request.url.path.split("/") if p]
        slug = {"api.ashbyhq.com": lambda: parts[2], "boards-api.greenhouse.io": lambda: parts[2],
                "api.lever.co": lambda: parts[2], "apply.workable.com": lambda: parts[4],
                "api.smartrecruiters.com": lambda: parts[2]}[request.url.host]()
        seen.append((request.url.host, slug))
        key = (request.url.host, slug)
        if key in fail:
            return httpx.Response(fail[key], json={})
        if key in boards:
            return httpx.Response(200, json=boards[key])
        if request.url.host == "api.smartrecruiters.com":
            return httpx.Response(200, json={"totalFound": 0, "content": []})
        return httpx.Response(404, json={})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    c.seen = seen
    return c


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(ats, "PAUSE", 0)


def row(con, wid):  # noqa: F811
    return db.row(con.execute("SELECT * FROM watchlist WHERE id=?", (wid,)).fetchone())


def test_paste_adds_new_companies_once(con):  # noqa: F811
    r = watch.add_companies(con, "Acme\n\n  acme  \nhttps://jobs.lever.co/beta\nqatarairways.com/careers\n")
    assert len(r["added"]) == 3 and r["existing"] == ["acme"] and r["known_board"] == 1
    acme, beta, qr = (row(con, i) for i in r["added"])
    assert acme["status"] == "new" and acme["careers_url"] == ""
    assert (beta["status"], beta["ats"], beta["ats_slug"]) == ("confirmed", "lever", "beta")
    assert beta["careers_url"] == "https://jobs.lever.co/beta"
    assert qr["status"] == "needs_run" and qr["careers_url"] == "https://qatarairways.com/careers"
    again = watch.add_companies(con, ["ACME Inc", "jobs.lever.co/beta"])
    assert again["added"] == [] and len(again["existing"]) == 2


def test_paste_limit(con):  # noqa: F811
    with pytest.raises(ValueError, match="200"):
        watch.add_companies(con, "\n".join(f"Company {i}" for i in range(201)))


def test_name_found_on_a_board_waits_for_confirmation(con):  # noqa: F811
    wid = watch.add_companies(con, "Acme Group")["added"][0]
    c = fake({("api.ashbyhq.com", "acme"): POSTINGS})
    r = watch.find_board(con, wid, client=c)
    assert (r["status"], r["ats"], r["ats_slug"]) == ("found", "ashby", "acme")
    assert r["candidate"]["url"] == "https://jobs.ashbyhq.com/acme"
    assert r["candidate"]["titles"][:2] == ["Senior Security Engineer", "Account Executive"]
    assert db.get_settings(con)  # settings still load
    confirmed = watch.confirm(con, wid)
    assert confirmed["status"] == "confirmed" and confirmed["careers_url"] == "https://jobs.ashbyhq.com/acme"
    assert confirmed["candidate"] is None


def test_not_this_one(con):  # noqa: F811
    wid = watch.add_companies(con, "Acme")["added"][0]
    watch.find_board(con, wid, client=fake({("api.ashbyhq.com", "acme"): POSTINGS}))
    r = watch.reject(con, wid)
    assert (r["status"], r["ats"], r["ats_slug"], r["candidate"]) == ("needs_run", None, "", None)


def test_nothing_found_needs_a_run(con):  # noqa: F811
    wid = watch.add_companies(con, "Nobody Here")["added"][0]
    c = fake()
    r = watch.find_board(con, wid, client=c)
    assert r["status"] == "needs_run"
    assert {h for h, _ in c.seen} == {"api.ashbyhq.com", "boards-api.greenhouse.io", "api.lever.co",
                                       "apply.workable.com", "api.smartrecruiters.com"}
    assert {s for _, s in c.seen} == {"nobodyhere", "nobody-here"}


def test_check_keeps_matching_jobs_in_fitting_places(con):  # noqa: F811
    con.execute("INSERT INTO searches(name, keywords, locations) VALUES ('A', '[\"SOC Lead\"]', '[]')")
    con.commit()
    wid = watch.add_companies(con, "jobs.ashbyhq.com/acme")["added"][0]
    r = watch.check(con, client=fake({("api.ashbyhq.com", "acme"): POSTINGS}))
    assert (r["checked"], r["added"], r["errors"]) == (1, 2, 0)
    jobs = db.rows(con.execute("SELECT * FROM jobs ORDER BY id"))
    assert [j["title"] for j in jobs] == ["Senior Security Engineer", "SOC Lead"]
    assert jobs[0]["description"] == POSTINGS["jobs"][0]["descriptionPlain"]
    assert (jobs[0]["company"], jobs[0]["source"], jobs[0]["work_mode"], jobs[0]["country"]) == (
        "Acme", "ashby", "remote", "Anywhere")
    assert (jobs[1]["country"], jobs[1]["status"]) == ("Qatar", "new")
    w = row(con, wid)
    assert (w["last_found"], w["last_error"]) == (2, "") and w["last_checked"]
    again = watch.check(con, client=fake({("api.ashbyhq.com", "acme"): POSTINGS}))
    assert (again["added"], again["merged"]) == (0, 2)


def test_check_skips_postings_older_than_the_age_setting(con):  # noqa: F811
    con.execute("INSERT INTO searches(name, keywords, locations) VALUES ('A', '[\"SOC Lead\"]', '[]')")
    con.commit()
    old = json.loads(json.dumps(POSTINGS))
    old["jobs"][0]["publishedAt"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    watch.add_companies(con, "jobs.ashbyhq.com/acme")
    r = watch.check(con, client=fake({("api.ashbyhq.com", "acme"): old}))
    assert r["added"] == 1  # the undated SOC Lead stays; the 3-day-old one is left out
    assert [j["title"] for j in db.rows(con.execute("SELECT title FROM jobs"))] == ["SOC Lead"]
    db.set_settings(con, {"max_posting_age_days": 5})
    assert watch.check(con, client=fake({("api.ashbyhq.com", "acme"): old}))["added"] == 1


def test_remote_only_leaves_out_onsite_jobs_abroad(con):  # noqa: F811
    con.execute("INSERT INTO searches(name, keywords, locations) VALUES ('A', '[\"SOC Lead\"]', '[]')")
    con.commit()
    db.set_settings(con, {"remote_only": True})
    watch.add_companies(con, "jobs.ashbyhq.com/acme")
    abroad = {"title": "SOC Manager", "location": "Riyadh, Saudi Arabia", "isRemote": False,
              "workplaceType": "OnSite", "jobUrl": "https://jobs.ashbyhq.com/acme/5", "descriptionPlain": "Riyadh."}
    postings = {"jobs": [*POSTINGS["jobs"], abroad]}
    watch.check(con, client=fake({("api.ashbyhq.com", "acme"): postings}))
    # Doha on-site stays (home country); Riyadh on-site and US-only remote are left out.
    assert sorted(j["title"] for j in db.rows(con.execute("SELECT title FROM jobs"))) == ["SOC Lead", "Senior Security Engineer"]


def test_too_old():
    cutoff = datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert watch.too_old("2026-12-01T00:00:00Z", cutoff)
    assert watch.too_old("2026-12-02", cutoff)
    assert not watch.too_old("2026-12-04T10:00:00+03:00", cutoff)
    assert not watch.too_old(None, cutoff) and not watch.too_old("not a date", cutoff)


def test_one_failing_board_does_not_stop_the_others(con):  # noqa: F811
    a, b = watch.add_companies(con, "jobs.ashbyhq.com/gone\njobs.ashbyhq.com/acme")["added"]
    r = watch.check(con, client=fake({("api.ashbyhq.com", "acme"): POSTINGS}))
    assert (r["checked"], r["errors"], r["added"]) == (2, 1, 2)
    assert row(con, a)["last_error"] == "board not found" and row(con, b)["last_found"] == 2


def test_only_one_check_at_a_time(con):  # noqa: F811
    assert watch.acquire(con)
    assert watch.check(con, client=fake())["busy"] is True
    watch.release(con)
    assert watch.check(con, client=fake())["busy"] is False


def test_unconfirmed_and_other_systems_are_not_checked(con):  # noqa: F811
    watch.add_companies(con, "Acme\nqatarairways.com")
    c = fake()
    assert watch.check(con, client=c)["checked"] == 0 and c.seen == []


def test_existing_rows_get_a_status(tmp_path, monkeypatch):
    for name, value in {"DATA_ROOT": tmp_path, "DATA_DIR": tmp_path / "copilot-data",
                        "DB_PATH": tmp_path / "copilot-data" / "copilot.db"}.items():
        monkeypatch.setattr(db, name, value)
    (tmp_path / "copilot-data").mkdir()
    c = db.connect()
    c.executescript("""CREATE TABLE watchlist (id INTEGER PRIMARY KEY, company TEXT NOT NULL, sector TEXT NOT NULL DEFAULT '',
        careers_url TEXT NOT NULL DEFAULT '', ats TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
        last_checked TEXT, notes TEXT NOT NULL DEFAULT '');
        INSERT INTO watchlist(company, careers_url, ats, notes) VALUES
          ('Supabase', 'https://jobs.ashbyhq.com/supabase', 'ashby', 'from a reel'),
          ('QNB', 'https://www.qnb.com/careers', '', 'banking');""")
    c.commit()
    db.init(c)
    sb, qnb = db.rows(c.execute("SELECT * FROM watchlist ORDER BY id"))
    assert (sb["status"], sb["ats_slug"], sb["notes"]) == ("confirmed", "supabase", "from a reel")
    assert (qnb["status"], qnb["careers_url"]) == ("needs_run", "https://www.qnb.com/careers")


# ------------------------------------------------------------ web and MCP

def test_web_and_mcp(con, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(watch, "_client", lambda: fake())
    monkeypatch.setattr(watch, "start_in_background", lambda fn, *a: calls.append((fn.__name__, a)))
    r = web.watchlist_bulk({"text": "Acme\njobs.lever.co/beta"})
    assert len(r["added"]) == 2 and calls == [("find_boards", (r["added"][:1],)), ("check_rows", (r["added"][1:],))]
    with pytest.raises(Exception):
        web.watchlist_bulk({"text": "x\n" * 201})
    m = mcp_server.add_watchlist_companies(["Gamma"])
    assert len(m["added"]) == 1 and m["rows"][0]["status"] == "needs_run"
    ok = mcp_server.update_watchlist(m["added"][0], ats="greenhouse", ats_slug="gamma", status="confirmed")
    assert (ok["ats"], ok["ats_slug"], ok["status"]) == ("greenhouse", "gamma", "confirmed")
    with pytest.raises(ValueError):
        mcp_server.update_watchlist(m["added"][0], ats_slug="../x")
    with pytest.raises(ValueError):
        mcp_server.update_watchlist(m["added"][0], status="whatever")
    assert mcp_server.check_watchlist_boards()["needs_run"][0]["company"] == "Acme"
    assert json.loads(json.dumps(db.rows(con.execute("SELECT * FROM watchlist"))))  # serialisable
