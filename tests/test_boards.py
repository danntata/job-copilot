"""Job boards the user adds by hand."""

import json

import pytest
from fastapi import HTTPException

from copilot import mcp_server, web
from test_queue import con  # noqa: F401  (fixture)


def search(con, name, sources):  # noqa: F811
    cur = con.execute("INSERT INTO searches(name, sources, keywords) VALUES (?,?,'[\"SOC\"]')", (name, json.dumps(sources)))
    con.commit()
    return cur.lastrowid


def sources(con, sid):  # noqa: F811
    return json.loads(con.execute("SELECT sources FROM searches WHERE id=?", (sid,)).fetchone()[0])


def test_new_board_joins_every_search(con):  # noqa: F811
    a, b = search(con, "A", ["linkedin"]), search(con, "B", [])
    board = web.create_board({"name": "Dice Jobs", "url": "dice.com/jobs", "notes": "US remote"})
    assert board["key"] == "dice_jobs" and board["url"] == "https://dice.com/jobs"
    assert sources(con, a) == ["linkedin", "dice_jobs"] and sources(con, b) == ["dice_jobs"]
    assert [x["key"] for x in mcp_server.get_run_context()["boards"]] == ["dice_jobs"]


def test_disabled_board_is_not_searched(con):  # noqa: F811
    board = web.create_board({"name": "Dice", "url": "https://dice.com"})
    web.update_board(board["id"], {"enabled": False})
    assert mcp_server.get_run_context()["boards"] == []
    assert len(web.list_boards()) == 1


def test_rename_keeps_key_and_ticks(con):  # noqa: F811
    a = search(con, "A", [])
    board = web.create_board({"name": "Dice", "url": "https://dice.com"})
    assert web.update_board(board["id"], {"name": "Dice US"})["key"] == "dice"
    assert sources(con, a) == ["dice"]


def test_delete_unticks_everywhere_but_keeps_other_sources(con):  # noqa: F811
    a = search(con, "A", ["linkedin"])
    board = web.create_board({"name": "Dice", "url": "https://dice.com"})
    web.delete_board(board["id"])
    assert sources(con, a) == ["linkedin"] and web.list_boards() == []


def test_key_never_clashes_with_built_in_or_other_boards(con):  # noqa: F811
    one = web.create_board({"name": "LinkedIn", "url": "https://example.com/a"})
    two = web.create_board({"name": "linkedin", "url": "https://example.com/b"})
    three = web.create_board({"name": "وظائف", "url": "https://example.com/c"})
    assert len({one["key"], two["key"], three["key"], "linkedin"}) == 4
    assert all(x["key"] for x in (one, two, three))


@pytest.mark.parametrize("body", [
    {"name": "", "url": "https://a.com"},
    {"name": "A", "url": ""},
    {"name": "A", "url": "javascript:alert(1)"},
    {"name": "A", "url": "file:///etc/passwd"},
    {"name": "A", "url": "https://user:secret@a.com"},
    {"name": "A", "url": "not a site"},
    {"name": "A", "url": "http://localhost:3200"},
    {"name": "A", "url": "http://127.0.0.1/x"},
    {"name": "A", "url": "https://a.com:99999"},
    {"name": "A", "url": "https://a.com", "search_url": "ftp://a.com/{keyword}"},
    {"name": "A", "url": "https://a.com", "search_url": "https://b.com/?q={keyword}"},
    {"name": "A", "url": "https://a.com", "search_url": "https://a.com/jobs"},
    {"name": "A", "url": "https://a.com", "search_url": "https://a.com/?q={keyword}&x={salary}"},
])
def test_bad_boards_refused(con, body):  # noqa: F811
    with pytest.raises(HTTPException) as e:
        web.create_board(body)
    assert e.value.status_code == 400 and web.list_boards() == []


def test_same_address_refused_on_create_and_edit(con):  # noqa: F811
    web.create_board({"name": "A", "url": "https://a.com/jobs/"})
    b = web.create_board({"name": "B", "url": "https://b.com"})
    with pytest.raises(HTTPException):
        web.create_board({"name": "A again", "url": "http://www.a.com/jobs"})
    with pytest.raises(HTTPException):
        web.update_board(b["id"], {"url": "https://a.com/jobs"})
    assert web.update_board(b["id"], {"url": "https://b.com"})["url"] == "https://b.com"


def test_search_link_kept_and_subdomain_allowed(con):  # noqa: F811
    b = web.create_board({"name": "A", "url": "https://www.a.com",
                          "search_url": "https://jobs.a.com/?q={keyword}&l={country}"})
    assert b["search_url"].endswith("{country}")
    assert web.update_board(b["id"], {"search_url": ""})["search_url"] == ""


def test_claude_records_result(con):  # noqa: F811
    b = web.create_board({"name": "A", "url": "https://a.com"})
    r = mcp_server.update_board(b["id"], result="12 postings, 3 relevant")
    assert r["last_checked"] and r["last_result"] == "12 postings, 3 relevant"
    with pytest.raises(ValueError):
        mcp_server.update_board(999, result="x")


def test_playbook_explains_boards(con):  # noqa: F811
    assert "update_board" in mcp_server.get_run_context()["playbook"]


def test_missing_board(con):  # noqa: F811
    for call in (lambda: web.update_board(9, {"name": "x"}), lambda: web.delete_board(9)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 404
