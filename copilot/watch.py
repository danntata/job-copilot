"""Watchlist companies: add them from a pasted list, find their job boards, check the boards.

Companies on one of the five public job systems (see ats.py) are read here, by the app, with no
tokens spent. Every other company is marked 'needs_run' and Claude reads it during a run.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import ats, db

MAX_LINES = 200
LOCK_KEY = "watch_check_lock"     # a settings row, so the dashboard and the connector share it
LOCK_MINUTES = 15


def _row(con, wid: int) -> dict:
    r = db.row(con.execute("SELECT * FROM watchlist WHERE id=?", (wid,)).fetchone())
    if not r:
        raise ValueError(f"No watchlist entry {wid}")
    return r


def _set(con, wid: int, **vals) -> dict:
    vals = {k: (json.dumps(v) if k == "candidate" and v is not None else v) for k, v in vals.items()}
    con.execute(f"UPDATE watchlist SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?", (*vals.values(), wid))
    con.commit()
    return _row(con, wid)


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": "job-copilot (personal job search)", "Accept": "application/json"})


# ------------------------------------------------------------------- adding

def add_companies(con, text) -> dict:
    """Add one company per line: a name or a web address. Skips ones already on the list."""
    lines = text.splitlines() if isinstance(text, str) else list(text or [])
    lines = [l.strip() for l in lines if l and l.strip()]
    if len(lines) > MAX_LINES:
        raise ValueError(f"At most {MAX_LINES} lines at a time; this has {len(lines)}.")
    names, boards = set(), set()
    for r in con.execute("SELECT company, ats, ats_slug FROM watchlist"):
        names.add(db._norm(r["company"], company=True))
        if r["ats_slug"]:
            boards.add((r["ats"], r["ats_slug"].lower()))
    added, existing, known = [], [], 0
    for line in lines:
        p = ats.parse_line(line)
        name = db._norm(p["company"], company=True)
        board = (p["ats"], p["slug"].lower()) if p["ats"] else None
        if (board and board in boards) or (not board and name in names) or not name:
            existing.append(line)
            continue
        status = "confirmed" if board else ("needs_run" if p["careers_url"] else "new")
        cur = con.execute(
            "INSERT INTO watchlist(company, sector, careers_url, ats, ats_slug, ats_region, status, notes)"
            " VALUES (?, '', ?, ?, ?, ?, ?, 'Added from a pasted list')",
            (p["company"][:200], p["careers_url"][:500], p["ats"], p["slug"], p["region"], status))
        added.append(cur.lastrowid)
        names.add(name)
        if board:
            boards.add(board)
            known += 1
    con.commit()
    return {"added": added, "existing": existing, "known_board": known}


# ------------------------------------------------------------ finding boards

def find_board(con, wid: int, client: httpx.Client | None = None) -> dict:
    """Try the company's name on the five systems. A hit waits for the owner to confirm it."""
    w = _row(con, wid)
    client = client or _client()
    for slug in ats.slug_candidates(w["company"]):
        for system in ats.SYSTEMS:
            try:
                posts = ats.fetch_postings(client, system, slug, max_pages=1)
            except ats.BoardError:
                posts = []
            time.sleep(ats.PAUSE)
            if posts:
                return _set(con, wid, status="found", ats=system, ats_slug=slug, ats_region="", last_error="",
                            candidate={"system": ats.LABELS[system], "url": ats.board_url(system, slug),
                                       "titles": [ats.title_of(system, p) for p in posts[:5]],
                                       "jobs": len(posts)})
    return _set(con, wid, status="needs_run", last_error="")


def find_boards(ids: list[int]) -> None:
    """Background: find boards for newly pasted names, one at a time."""
    con = db.connect()
    with _client() as client:
        for wid in ids:
            try:
                find_board(con, wid, client)
            except Exception as e:   # one bad row must not stop the rest
                _set(con, wid, status="error", last_error=str(e)[:200])
    con.close()


def confirm(con, wid: int) -> dict:
    w = _row(con, wid)
    if w["status"] != "found" or not w["ats_slug"]:
        raise ValueError("There is no board waiting for confirmation")
    url = (w["candidate"] or {}).get("url") or ats.board_url(w["ats"], w["ats_slug"], w["ats_region"])
    return _set(con, wid, status="confirmed", candidate=None, careers_url=w["careers_url"] or url)


def reject(con, wid: int) -> dict:
    _row(con, wid)
    return _set(con, wid, status="needs_run", ats="", ats_slug="", ats_region="", candidate=None)


# ------------------------------------------------------------------ checking

def acquire(con) -> bool:
    """Take the one-check-at-a-time lock; a lock older than LOCK_MINUTES is stale."""
    t = time.time()
    cur = con.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        " WHERE CAST(settings.value AS REAL) < ?", (LOCK_KEY, str(t), t - LOCK_MINUTES * 60))
    con.commit()
    return cur.rowcount == 1


def release(con) -> None:
    con.execute("DELETE FROM settings WHERE key=?", (LOCK_KEY,))
    con.commit()


def running(con) -> bool:
    r = con.execute("SELECT value FROM settings WHERE key=?", (LOCK_KEY,)).fetchone()
    return bool(r) and float(r[0]) > time.time() - LOCK_MINUTES * 60


def _keywords(con) -> list[str]:
    kws = list(ats.BUILT_IN_TERMS)
    for (k,) in con.execute("SELECT keywords FROM searches WHERE enabled=1"):
        kws += json.loads(k or "[]")
    return kws


def check(con, watch_ids: list[int] | None = None, client: httpx.Client | None = None) -> dict:
    """Read every confirmed board on the five systems and add the jobs worth a look."""
    out = {"checked": 0, "added": 0, "merged": 0, "errors": 0, "busy": False}
    if not acquire(con):
        out["busy"] = True
        return out
    try:
        q = f"SELECT * FROM watchlist WHERE enabled=1 AND status='confirmed' AND ats IN ({','.join('?' * len(ats.SYSTEMS))})"
        args = list(ats.SYSTEMS)
        if watch_ids:
            q += f" AND id IN ({','.join('?' * len(watch_ids))})"
            args += [int(i) for i in watch_ids]
        rows = db.rows(con.execute(q + " ORDER BY id", args))
        keywords = _keywords(con)
        own = client is None
        client = client or _client()
        try:
            for w in rows:
                out["checked"] += 1
                try:
                    kept = _check_one(con, w, client, keywords, out)
                    _set(con, w["id"], last_checked=db.now(), last_found=kept, last_error="")
                except ats.BoardError as e:
                    out["errors"] += 1
                    _set(con, w["id"], last_checked=db.now(), last_error=str(e)[:200])
        finally:
            if own:
                client.close()
    finally:
        release(con)
    return out


def _cutoff(settings: dict) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=int(settings.get("max_posting_age_days") or 2))


def too_old(posted_at, cutoff: datetime) -> bool:
    """True when the posting has a date and it is before the cut-off. Undated postings are kept."""
    if not posted_at:
        return False
    try:
        when = datetime.fromisoformat(str(posted_at).strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when < cutoff


def _check_one(con, w: dict, client, keywords: list[str], out: dict) -> int:
    system, slug = w["ats"], w["ats_slug"]
    settings = db.get_settings(con)
    cutoff, remote_only = _cutoff(settings), bool(settings.get("remote_only"))
    kept = 0
    for raw in ats.fetch_postings(client, system, slug, w["ats_region"] or ""):
        if not ats.title_matches(ats.title_of(system, raw), keywords):
            continue
        job = ats.to_job(system, raw, w["company"])
        if too_old(job.get("posted_at"), cutoff) or not ats.location_fits(job, remote_only):
            continue
        if system == "smartrecruiters":
            job = ats.to_job(system, ats.posting_detail(client, system, slug, raw), w["company"])
        job.pop("country_hint", None)
        r = db.add_job(con, job)
        if r["result"] == "created":
            out["added"] += 1
        elif r["result"] == "merged":
            out["merged"] += 1
        kept += 1
    return kept


def check_rows(ids: list[int] | None = None) -> None:
    """Background: check boards (all confirmed ones when ids is empty)."""
    con = db.connect()
    try:
        check(con, ids or None)
    finally:
        con.close()


def start_in_background(fn, *args) -> None:
    threading.Thread(target=fn, args=args, daemon=True).start()
