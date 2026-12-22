"""Local dashboard: http://localhost:3200"""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

import os
import re
import shutil

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import backup as bk
from . import db, forms, review, watch

RM_DATA = Path(os.environ.get("JC_RM_DATA", "/rm-data"))
HOST_DATA_DIR = os.environ.get("JC_HOST_DATA_DIR", str(db.DATA_ROOT))

app = FastAPI(title="Job Copilot")


@app.middleware("http")
async def no_stale_pages(request, call_next):
    """Browsers must re-check the page and scripts, so an update shows up on the next reload."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp
STATIC = Path(__file__).parent / "static"


def con():
    return db.connect()


@app.on_event("startup")
def _startup() -> None:
    db.init()


# ---------------------------------------------------------------- summary

@app.get("/api/summary")
def summary():
    c = con()
    by_status = {r["status"]: r["n"] for r in c.execute(
        "SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
    s = db.get_settings(c)
    last = db.row(c.execute("SELECT * FROM runs WHERE kind!='tailor' ORDER BY id DESC LIMIT 1").fetchone())
    review_answers = c.execute(
        "SELECT COUNT(*) FROM answers WHERE status='needs_review'").fetchone()[0]
    due = c.execute(
        "SELECT COUNT(*) FROM jobs WHERE follow_up_date IS NOT NULL AND follow_up_date <= date('now')"
        " AND status IN ('applied','contacted','interviewing')").fetchone()[0]
    return {
        "by_status": by_status,
        "total": sum(by_status.values()),
        "tailored_today": db.tailored_today(c),
        "daily_cap": s["daily_cap"],
        "queued": by_status.get("queued", 0),
        "auto_tailor": s["auto_tailor"],
        "last_run": last,
        "answers_to_review": review_answers,
        "follow_ups_due": due,
        "current_run": db.row(c.execute("SELECT id, kind, started_at, step FROM runs WHERE status='running'"
                                        " ORDER BY id DESC LIMIT 1").fetchone()),
        "helper_url": f"http://127.0.0.1:{os.environ.get('HELPER_PORT', '3299')}",
        "masters_waiting": c.execute("SELECT COUNT(*) FROM masters WHERE status='waiting_import'").fetchone()[0],
    }


@app.get("/api/setup")
def setup_status():
    c = con()
    s = db.get_settings(c)
    core_open = c.execute("SELECT COUNT(*) FROM answers WHERE core=1 AND answer=''").fetchone()[0]
    return {
        "data_folder": HOST_DATA_DIR,
        "steps": [
            {"key": "profile", "label": "Add your name", "done": bool(s["profile_name"]), "href": "#settings"},
            {"key": "masters", "label": "Upload at least one master CV", "href": "#masters",
             "done": c.execute("SELECT COUNT(*) FROM masters WHERE status!='archived'").fetchone()[0] > 0},
            {"key": "searches", "label": "Create a search with job titles and locations", "href": "#searches",
             "done": c.execute("SELECT COUNT(*) FROM searches WHERE enabled=1 AND keywords!='[]' AND locations!='[]'").fetchone()[0] > 0},
            {"key": "authorisation", "label": "Say where you can legally work", "href": "#settings",
             "done": bool(s["work_authorization"])},
            {"key": "answers", "label": f"Answer the starting questions ({core_open} left)", "href": "#answers",
             "done": core_open == 0},
            {"key": "run", "label": "Run the copilot once", "href": "#settings",
             "done": c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] > 0},
        ],
    }


# --------------------------------------------------------------- settings

@app.get("/api/settings")
def get_settings():
    return db.get_settings(con())


@app.put("/api/settings")
def put_settings(values: dict = Body(...)):
    try:
        return db.set_settings(con(), values)
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- masters

ALLOWED_CV = {".docx", ".doc", ".pdf", ".md", ".txt"}


def _master_view(m: dict, s: dict) -> dict:
    m["editor_url"] = f"{s['resume_matcher_public_url']}/builder?id={m['rm_resume_id']}" if m.get("rm_resume_id") else ""
    m["file_exists"] = (db.DATA_ROOT / m["file_path"]).exists()
    return m


@app.get("/api/masters")
def masters(include_archived: bool = False):
    c = con()
    s = db.get_settings(c)
    sql = "SELECT * FROM masters" + ("" if include_archived else " WHERE status!='archived'") + " ORDER BY status='archived', id"
    return [_master_view(m, s) for m in db.rows(c.execute(sql))]


def _save_upload(f: UploadFile) -> str:
    ext = Path(f.filename or "").suffix.lower()
    if ext not in ALLOWED_CV:
        raise HTTPException(400, f"Upload a Word, PDF, Markdown or text file (got {ext or 'no extension'})")
    db.MASTERS_DIR.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[/\\:*?"<>|]', "", Path(f.filename).stem).strip() or "CV"
    dest = db.MASTERS_DIR / f"{stem}{ext}"
    i = 2
    while dest.exists():
        dest = db.MASTERS_DIR / f"{stem} ({i}){ext}"
        i += 1
    with dest.open("wb") as out:
        shutil.copyfileobj(f.file, out)
    return dest.relative_to(db.DATA_ROOT).as_posix()


@app.post("/api/masters")
def upload_master(file: UploadFile = File(...), label: str = Form("")):
    c = con()
    rel = _save_upload(file)
    first = c.execute("SELECT COUNT(*) FROM masters WHERE status!='archived'").fetchone()[0] == 0
    cur = c.execute("INSERT INTO masters(label, track, region, file_path, status, uploaded_at, is_fallback) VALUES (?,'','',?,?,?,?)",
                    (label.strip() or Path(rel).stem, rel, "waiting_import", db.now(), 1 if first else 0))
    c.commit()
    return _master_view(db.row(c.execute("SELECT * FROM masters WHERE id=?", (cur.lastrowid,)).fetchone()), db.get_settings(c))


@app.post("/api/masters/{master_id}/replace")
def replace_master(master_id: int, file: UploadFile = File(...)):
    c = con()
    old = db.row(c.execute("SELECT * FROM masters WHERE id=?", (master_id,)).fetchone())
    if not old:
        raise HTTPException(404, "not found")
    rel = _save_upload(file)
    cur = c.execute(
        "INSERT INTO masters(label, track, region, used_for, file_path, status, uploaded_at, title_groups,"
        " locations, is_fallback, replaces_id) VALUES (?,?,?,?,?,?,?,?,?,0,?)",
        (old["label"], old["track"], old["region"], old["used_for"], rel, "waiting_import", db.now(),
         json.dumps(old["title_groups"] or []), json.dumps(old["locations"] or []), master_id))
    c.commit()
    return {"id": cur.lastrowid, "replaces": master_id}


@app.put("/api/masters/{master_id}")
def update_master(master_id: int, m: dict = Body(...)):
    c = con()
    vals = {k: (json.dumps(v) if k in ("title_groups", "locations") else v)
            for k, v in m.items() if k in {"label", "used_for", "title_groups", "locations", "is_fallback", "notes", "status"}}
    if vals.get("status") not in (None, "archived", "ready", "waiting_import"):
        raise HTTPException(400, "bad status")
    if vals.get("is_fallback"):
        c.execute("UPDATE masters SET is_fallback=0")
    if vals:
        c.execute(f"UPDATE masters SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?", (*vals.values(), master_id))
        c.commit()
    return _master_view(db.row(c.execute("SELECT * FROM masters WHERE id=?", (master_id,)).fetchone()), db.get_settings(c))


@app.get("/api/runs")
def runs(limit: int = 30):
    return db.rows(con().execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)))


@app.post("/api/runs/close")
def close_runs(body: dict = Body(...)):
    """Mark runs that ended without finish_run as failed. The helper calls this when Claude exits.
    Only runs started between 'since' and 'before' (ISO, UTC) are touched."""
    c = con()
    cur = c.execute("UPDATE runs SET status='failed', finished_at=?, step='', log=log || ? WHERE status='running'"
                    " AND started_at>=? AND started_at<=?",
                    (db.now(), (body.get("reason") or "Stopped before finishing.")[:500],
                     body.get("since") or "", body.get("before") or db.now()))
    c.commit()
    return {"closed": cur.rowcount}


# --------------------------------------------------- searches / watchlist

def _crud(table: str, fields: set[str], json_fields: set[str] = frozenset()):
    def enc(d):
        return {k: (json.dumps(v) if k in json_fields else v) for k, v in d.items() if k in fields}

    @app.get(f"/api/{table}", name=f"list_{table}")
    def _list():
        return db.rows(con().execute(f"SELECT * FROM {table} ORDER BY id"))

    @app.post(f"/api/{table}", name=f"create_{table}")
    def _create(item: dict = Body(...)):
        c, v = con(), enc(item)
        if not v:
            raise HTTPException(400, "nothing to save")
        cur = c.execute(f"INSERT INTO {table} ({', '.join(v)}) VALUES ({', '.join('?' * len(v))})",
                        tuple(v.values()))
        c.commit()
        return db.row(c.execute(f"SELECT * FROM {table} WHERE id=?", (cur.lastrowid,)).fetchone())

    @app.put(f"/api/{table}/{{item_id}}", name=f"update_{table}")
    def _update(item_id: int, item: dict = Body(...)):
        c, v = con(), enc(item)
        if v:
            c.execute(f"UPDATE {table} SET {', '.join(f'{k}=?' for k in v)} WHERE id=?",
                      (*v.values(), item_id))
            c.commit()
        return db.row(c.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone())

    @app.delete(f"/api/{table}/{{item_id}}", name=f"delete_{table}")
    def _delete(item_id: int):
        c = con()
        c.execute(f"DELETE FROM {table} WHERE id=?", (item_id,))
        c.commit()
        return {"deleted": item_id}


_crud("searches", {"name", "title_group", "scopes", "keywords", "sources", "priority", "enabled", "notes", "locations"},
      {"scopes", "keywords", "sources", "locations"})
_crud("watchlist", {"company", "sector", "careers_url", "ats", "enabled", "notes"})


@app.post("/api/watchlist/bulk")
def watchlist_bulk(body: dict = Body(...)):
    """Paste companies, one per line. Names are looked up on the job systems in the background;
    board addresses are checked straight away."""
    c = con()
    try:
        r = watch.add_companies(c, str(body.get("text") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r["added"]:
        marks = ",".join("?" * len(r["added"]))
        st = dict(c.execute(f"SELECT id, status FROM watchlist WHERE id IN ({marks})", r["added"]).fetchall())
        to_find = [i for i in r["added"] if st[i] == "new"]
        to_check = [i for i in r["added"] if st[i] == "confirmed"]
        if to_find:
            watch.start_in_background(watch.find_boards, to_find)
        if to_check:
            watch.start_in_background(watch.check_rows, to_check)
    return r


@app.post("/api/watchlist/{item_id}/confirm")
def watchlist_confirm(item_id: int):
    try:
        w = watch.confirm(con(), item_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    watch.start_in_background(watch.check_rows, [item_id])
    return w


@app.post("/api/watchlist/{item_id}/reject")
def watchlist_reject(item_id: int):
    try:
        return watch.reject(con(), item_id)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/watchlist/check")
def watchlist_check(body: dict = Body(default={})):
    """Check confirmed boards now: the ones in ids, or all of them."""
    if watch.running(con()):
        raise HTTPException(409, "A check is already running")
    ids = [int(i) for i in (body or {}).get("ids") or []]
    watch.start_in_background(watch.check_rows, ids)
    return {"started": True}


@app.get("/api/watchlist/state")
def watchlist_state():
    return {"checking": watch.running(con())}


# -------------------------------------------------------------- job boards

def _site(raw: str) -> tuple[str, str]:
    """(address, host without www) for a public http(s) address, or a 400 saying what's wrong."""
    raw = (raw or "").strip()
    if raw and not re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.I):
        raw = "https://" + raw
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").lower()
        u.port     # raises if it isn't a valid port
    except ValueError:
        raise HTTPException(400, "That web address isn't valid")
    if u.scheme not in ("http", "https") or re.search(r"\s", raw) or "." not in host:
        raise HTTPException(400, "Enter the board's web address, like https://www.example.com/jobs")
    if u.username or u.password:
        raise HTTPException(400, "Leave the sign-in details out of the web address")
    try:
        public = ipaddress.ip_address(host).is_global
    except ValueError:
        public = not host.endswith((".local", ".localhost", ".internal"))
    if not public:
        raise HTTPException(400, "That address is on this computer or network, not a public job board")
    return raw, host.removeprefix("www.")


def _same_page(url: str) -> str:
    u = urlsplit(url)
    return f"{(u.hostname or '').lower().removeprefix('www.')}{u.path.rstrip('/')}?{u.query}"


def _board_fields(c, body: dict, old: dict | None = None) -> dict:
    v = {k: body[k] for k in ("name", "url", "search_url", "notes", "enabled") if k in body}
    for k in ("name", "url", "search_url", "notes"):
        if k in v:
            v[k] = str(v[k] or "").strip()[:1000]
    if "enabled" in v:
        v["enabled"] = 1 if v["enabled"] else 0
    merged = {"name": "", "url": "", "search_url": "", **(old or {}), **v}
    if not merged["name"]:
        raise HTTPException(400, "Give the board a name")
    if "url" in v or not old:
        merged["url"] = v["url"] = _site(merged["url"])[0]
        for r in c.execute("SELECT id, name, url FROM boards"):
            if r["id"] != (old or {}).get("id") and _same_page(r["url"]) == _same_page(v["url"]):
                raise HTTPException(400, f"You already added this address as {r['name']}")
    if merged["search_url"] and ("search_url" in v or "url" in v):
        link, host = _site(merged["search_url"])
        site = _site(merged["url"])[1]
        if host != site and not host.endswith("." + site) and not site.endswith("." + host):
            raise HTTPException(400, "The search link must be on the same site as the board")
        if "{keyword}" not in link:
            raise HTTPException(400, "Put {keyword} where the job title goes in the search link")
        if set(re.findall(r"\{(.*?)\}", link)) - {"keyword", "country"}:
            raise HTTPException(400, "The search link can only use {keyword} and {country}")
        v["search_url"] = link
    return v


def _board(c, board_id: int) -> dict:
    b = db.row(c.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone())
    if not b:
        raise HTTPException(404, "not found")
    return b


def _edit_sources(c, change) -> None:
    for r in c.execute("SELECT id, sources FROM searches").fetchall():
        c.execute("UPDATE searches SET sources=? WHERE id=?", (json.dumps(change(json.loads(r["sources"] or "[]"))), r["id"]))


@app.get("/api/boards")
def list_boards():
    return db.rows(con().execute("SELECT * FROM boards ORDER BY name COLLATE NOCASE"))


@app.post("/api/boards")
def create_board(body: dict = Body(...)):
    c = con()
    v = _board_fields(c, body)
    base = re.sub(r"[^a-z0-9]+", "_", v["name"].lower()).strip("_")[:40] or "board"
    taken = db.BUILT_IN_SOURCES | {r["key"] for r in c.execute("SELECT key FROM boards")}
    key, n = base, 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    cur = c.execute("INSERT INTO boards(key, name, url, search_url, notes) VALUES (?,?,?,?,?)",
                    (key, v["name"], v["url"], v.get("search_url", ""), v.get("notes", "")))
    _edit_sources(c, lambda s: [*s, key])
    c.commit()
    return _board(c, cur.lastrowid)


@app.put("/api/boards/{board_id}")
def update_board(board_id: int, body: dict = Body(...)):
    c = con()
    v = _board_fields(c, body, _board(c, board_id))
    if v:
        c.execute(f"UPDATE boards SET {', '.join(f'{k}=?' for k in v)} WHERE id=?", (*v.values(), board_id))
        c.commit()
    return _board(c, board_id)


@app.delete("/api/boards/{board_id}")
def delete_board(board_id: int):
    c = con()
    key = _board(c, board_id)["key"]
    c.execute("DELETE FROM boards WHERE id=?", (board_id,))
    _edit_sources(c, lambda s: [x for x in s if x != key])
    c.commit()
    return {"deleted": board_id}


# -------------------------------------------------------------------- jobs

SORTS = {
    "score": "COALESCE(fit_score, -1) DESC, found_at DESC",
    "newest": "COALESCE(posted_at, found_at) DESC",
    "found": "found_at DESC",
    "company": "company COLLATE NOCASE, title COLLATE NOCASE",
}


@app.get("/api/jobs")
def list_jobs(
    status: str | None = None,
    eligibility: str | None = None,
    scope: str | None = None,
    q: str | None = None,
    min_score: int | None = None,
    sort: str = "score",
    limit: int = Query(300, le=2000),
):
    where, args = [], []
    if status:
        sts = status.split(",")
        where.append(f"status IN ({','.join('?' * len(sts))})")
        args += sts
    if eligibility:
        if eligibility == "unscored":
            where.append("eligibility IS NULL")
        else:
            where.append("eligibility=?")
            args.append(eligibility)
    if scope:
        where.append("scope=?")
        args.append(scope)
    if min_score is not None:
        where.append("fit_score>=?")
        args.append(min_score)
    if q:
        where.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)")
        args += [f"%{q}%"] * 3
    sql = ("SELECT id, title, company, location, country, scope, work_mode, source, sources, posted_at,"
           " found_at, salary_text, salary_qar_month, eligibility, skip_reason, fit_score, master_id, location_priority,"
           " status, override, follow_up_date, applied_at, tailored_at, prefill_status, apply_url, url,"
           " submit_status, submit_note,"
           " (form IS NOT NULL AND json_valid(form) AND json_array_length(json_extract(form, '$.fields')) > 0) AS submittable"
           " FROM jobs")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {SORTS.get(sort, SORTS['score'])} LIMIT ?"
    return db.rows(con().execute(sql, (*args, limit)))


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    j = db.get_job(con(), job_id)
    if not j:
        raise HTTPException(404, "not found")
    j["form_problems"] = forms.problems(j.get("form"))
    return j


def _clean_screening(items) -> list[dict]:
    """Screening answers as the owner edited them: a list of question/answer pairs, plain text."""
    if not isinstance(items, list) or len(items) > 100:
        raise HTTPException(400, "screening must be a list of at most 100 questions")
    out = []
    for s in items:
        if not isinstance(s, dict) or not isinstance(s.get("question"), str) or not isinstance(s.get("answer", ""), str):
            raise HTTPException(400, "each screening item needs a question and an answer as text")
        if len(s["question"]) > 2000 or len(s.get("answer", "")) > 20000:
            raise HTTPException(400, "screening text is too long")
        item = {"question": s["question"], "answer": s.get("answer", ""), "needs_review": bool(s.get("needs_review"))}
        if isinstance(s.get("answer_id"), int):
            item["answer_id"] = s["answer_id"]
        out.append(item)
    return out


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: int, fields: dict = Body(...)):
    allowed = {"status", "notes", "follow_up_date", "eligibility", "skip_reason", "override",
               "cover_letter", "outreach", "screening", "apply_url", "tailor_notes"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if "screening" in fields:
        fields["screening"] = _clean_screening(fields["screening"])
    c = con()
    try:
        if fields.get("status") == "ready":
            review.approve(c, job_id)
            fields.pop("status")
            if not fields:
                return db.get_job(c, job_id)
        elif "status" in fields:
            fields["approved_hash"] = ""
            if fields["status"] == "tailored":
                fields["submit_status"], fields["submit_note"] = "", ""
        return db.update_job(c, job_id, fields)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{job_id}/form")
def job_form_answer(job_id: int, body: dict = Body(...)):
    """The owner's answer to one question on the application form."""
    try:
        return review.owner_answer(con(), job_id, str(body.get("key") or ""), body.get("answer"))
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------- submitting
# The dashboard checks and queues; the helper on the owner's computer does the browser work and
# reports back. Nothing is queued without the owner's click.

SUBMIT_STATES = {"submitting", "needs_you", "unconfirmed", "submitted", "failed"}


@app.post("/api/submit")
def submit_queue(body: dict = Body(...)):
    c = con()
    queued, refused = [], []
    for jid in [int(i) for i in (body.get("ids") or [])][:50]:
        j = db.get_job(c, jid)
        reason = ""
        if not j:
            reason = "not found"
        elif j["submit_status"] in ("queued", "submitting"):
            reason = "already being submitted"
        elif j["submit_status"] == "unconfirmed":
            reason = ("it may already have been sent: check your email first. If it wasn't, press Back to review, "
                      "then approve and submit again")
        elif j["status"] != "ready":
            reason = "not approved"
        elif not (j.get("form") or {}).get("fields"):
            reason = "this site's form isn't read by the app: use Prepare"
        elif j["approved_hash"] != forms.approval_hash(j["form"], j.get("cv_file") or "", j.get("cover_file") or ""):
            db.update_job(c, jid, {"status": "tailored", "approved_hash": ""}, event="changed after approval")
            reason = "it changed after you approved it; approve it again"
        else:
            ok, why = review.recheck(c, jid)
            if not ok:
                reason = why
        if reason:
            refused.append({"id": jid, "reason": reason})
            continue
        db.update_job(c, jid, {"submit_status": "queued", "submit_note": ""}, event="submit requested")
        queued.append(jid)
    return {"queued": queued, "refused": refused}


@app.post("/api/submit/cancel")
def submit_cancel(body: dict = Body(...)):
    c = con()
    for jid in [int(i) for i in (body.get("ids") or [])]:
        c.execute("UPDATE jobs SET submit_status='', submit_note='' WHERE id=? AND submit_status='queued'", (jid,))
    c.commit()
    return {"ok": True}


@app.get("/api/submit/status")
def submit_status():
    rows = db.rows(con().execute("SELECT id, title, company, submit_status, submit_note FROM jobs"
                                 " WHERE submit_status IN ('queued','submitting','needs_you')"))
    return {"busy": any(r["submit_status"] in ("queued", "submitting") for r in rows), "jobs": rows}


@app.get("/api/jobs/{job_id}/submission")
def job_submission(job_id: int):
    """What the helper needs to submit one approved application."""
    j = db.get_job(con(), job_id)
    if not j:
        raise HTTPException(404, "not found")
    form = j.get("form") or {}
    approved = (j["status"] == "ready" and j["submit_status"] in ("queued", "submitting")
                and j["approved_hash"] == forms.approval_hash(form, j.get("cv_file") or "", j.get("cover_file") or ""))
    return {"id": j["id"], "approved": approved, "system": form.get("system", ""),
            "apply_page": form.get("apply_page") or j.get("apply_url") or "", "fields": form.get("fields") or [],
            "folder": j.get("folder") or "", "cv_file": j.get("cv_file") or "", "cover_file": j.get("cover_file") or ""}


@app.post("/api/jobs/{job_id}/submit-result")
def submit_result(job_id: int, body: dict = Body(...)):
    c = con()
    j = db.get_job(c, job_id)
    status = body.get("status")
    if not j or status not in SUBMIT_STATES:
        raise HTTPException(400, "unknown job or status")
    if j["submit_status"] not in ("queued", "submitting"):
        raise HTTPException(409, "this job isn't being submitted")
    note = str(body.get("note") or "")[:300]
    if status == "submitted":
        from datetime import date, timedelta
        return db.update_job(c, job_id, {
            "status": "applied", "submit_status": "submitted", "submit_note": note, "submitted_at": db.now(),
            "follow_up_date": (date.today() + timedelta(days=5)).isoformat(), "prefill_status": "submitted"},
            event="submitted by Job Copilot")
    return db.update_job(c, job_id, {"submit_status": status, "submit_note": note},
                         event=f"submit: {status}" if status != "submitting" else None)


@app.post("/api/jobs/{job_id}/prepare")
def prepare_job(job_id: int):
    c = con()
    j = db.get_job(c, job_id)
    if not j or j["status"] != "ready":
        raise HTTPException(400, "Approve it first")
    db.update_job(c, job_id, {"submit_status": "needs_you", "submit_note": "Opened in a browser window for you to finish and submit."},
                  event="prepared for you")
    return job_submission(job_id)


@app.post("/api/jobs/{job_id}/queue")
def queue_job(job_id: int):
    c = con()
    j = db.get_job(c, job_id)
    if not j:
        raise HTTPException(404, "not found")
    if j["status"] not in ("new", "skipped"):
        raise HTTPException(400, f"job is already {j['status']}")
    return db.update_job(c, job_id, {"status": "queued", "override": 1 if j["eligibility"] == "skip" else j["override"]},
                         event="queued by you")


@app.post("/api/jobs/{job_id}/retailor")
def retailor_job(job_id: int, body: dict = Body(default={})):
    c = con()
    j = db.get_job(c, job_id)
    if not j:
        raise HTTPException(404, "not found")
    fields = {"status": "queued"}
    if "tailor_notes" in body:
        fields["tailor_notes"] = body["tailor_notes"]
    return db.update_job(c, job_id, fields, event="re-tailor requested")


@app.get("/api/jobs/{job_id}/file/{kind}")
def job_file(job_id: int, kind: str):
    j = db.get_job(con(), job_id)
    if not j or kind not in ("cv", "cover"):
        raise HTTPException(404, "not found")
    name = j["cv_file"] if kind == "cv" else j["cover_file"]
    if not name or not j["folder"]:
        raise HTTPException(404, "file not created yet")
    # Some jobs were saved with the Word file's name; the PDF made with it is what a browser can show.
    name = Path(name).with_suffix(".pdf").name
    path = (db.APPLICATIONS / j["folder"] / name).resolve()
    if db.APPLICATIONS.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "file missing")
    return FileResponse(path, media_type="application/pdf", filename=name,
                        content_disposition_type="inline")


# ----------------------------------------------------------------- answers

@app.get("/api/answers")
def answers(status: str | None = None, q: str | None = None):
    where, args = [], []
    if status:
        where.append("status=?")
        args.append(status)
    if q:
        where.append("(question LIKE ? OR answer LIKE ? OR category LIKE ?)")
        args += [f"%{q}%"] * 3
    sql = "SELECT * FROM answers"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY core DESC, category, id"
    return db.rows(con().execute(sql, args))


@app.post("/api/answers")
def create_answer(a: dict = Body(...)):
    c = con()
    cur = c.execute(
        "INSERT INTO answers(category, question, answer, source, status, notes, updated_at) VALUES (?,?,?,?,?,?,?)",
        (a.get("category") or "Other", a["question"], a.get("answer", ""), "you",
         a.get("status", "approved"), a.get("notes", ""), db.now()))
    c.commit()
    return db.row(c.execute("SELECT * FROM answers WHERE id=?", (cur.lastrowid,)).fetchone())


@app.put("/api/answers/{answer_id}")
def update_answer(answer_id: int, a: dict = Body(...)):
    c = con()
    fields = {k: v for k, v in a.items() if k in {"category", "question", "answer", "status", "notes"}}
    if not fields:
        raise HTTPException(400, "nothing to save")
    fields["updated_at"] = db.now()
    c.execute(f"UPDATE answers SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
              (*fields.values(), answer_id))
    c.commit()
    return db.row(c.execute("SELECT * FROM answers WHERE id=?", (answer_id,)).fetchone())


@app.delete("/api/answers/{answer_id}")
def delete_answer(answer_id: int):
    c = con()
    c.execute("DELETE FROM answers WHERE id=?", (answer_id,))
    c.commit()
    return {"deleted": answer_id}


# ---------------------------------------------------------------- backups

@app.get("/api/backups")
def list_backups():
    db.BACKUPS.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(db.BACKUPS.glob("*.zip"), reverse=True):
        try:
            man = bk.read_manifest(p)
        except Exception:
            man = {}
        out.append({"name": p.name, "bytes": p.stat().st_size, "manifest": man})
    return {"folder": f"{HOST_DATA_DIR.rstrip('/')}/copilot-data/backups", "backups": out}


@app.post("/api/backups")
def create_backup():
    p = bk.make_backup(db.DATA_ROOT, RM_DATA if RM_DATA.exists() else None, db.BACKUPS)
    return {"name": p.name, "bytes": p.stat().st_size, "manifest": bk.read_manifest(p)}


@app.get("/api/backups/{name}")
def download_backup(name: str):
    p = (db.BACKUPS / name).resolve()
    if p.parent != db.BACKUPS.resolve() or not p.exists():
        raise HTTPException(404, "not found")
    return FileResponse(p, media_type="application/zip", filename=name)


@app.post("/api/backups/upload")
def upload_backup(file: UploadFile = File(...)):
    if not (file.filename or "").endswith(".zip"):
        raise HTTPException(400, "Choose a Job Copilot backup (.zip)")
    db.BACKUPS.mkdir(parents=True, exist_ok=True)
    dest = db.BACKUPS / Path(file.filename).name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        man = bk.read_manifest(dest)
    except Exception:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "That file isn't a Job Copilot backup")
    return {"name": dest.name, "manifest": man}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
