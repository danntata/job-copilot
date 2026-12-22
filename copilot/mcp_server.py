"""Claude's connector to the Job Copilot database.

Claude is the engine: it searches (Apify, Firecrawl), scores, tailors (Resume Matcher) and
prefills. This server only stores and serves the copilot's state, so every step is visible
in the dashboard at http://localhost:3200.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from . import ats as ats_mod
from . import cv, db, review, watch

INSTRUCTIONS = """Job Copilot stores the job search; you do the thinking. The full run playbook is
RUN.md in the job-copilot repository (get_run_context returns it as 'playbook'). Summary:
1. get_run_context: settings (incl. tailoring rules), enabled searches with their locations, the
   watchlist, masters (import any waiting_import first), the 'since' cut-off and the daily cap left.
   Call start_run, keep the run_id, and call report_progress at each step.
2. Search every enabled source for postings since the cut-off (Apify actors for LinkedIn, Bayt,
   GulfTalent, NaukriGulf; Firecrawl for Indeed, Workable, SmartRecruiters, company ATS boards and
   watchlist career pages). Send results in batches to add_jobs; duplicates merge automatically.
3. list_jobs(unscored=True), read each posting, then score_job: eligibility (apply / unclear /
   skip with a reason), fit 0-100, the master CV to use, and a one-line rationale.
4. get_tailor_queue, then for each job: get_cv_outline, build_tailored_cv (a copy of the master
   Word file with your edits), build_cover_letter, then save_tailoring. To tailor only the queued
   jobs without searching, start with get_tailor_context instead of get_run_context.
5. finish_run with counts and a short log.
Rules: never invent facts; facts of record (employers, titles, dates, certifications, contact
details) never change; answers come from list_answers and new questions are saved with
save_answer(status='needs_review'). Never submit an application: the user presses submit."""

mcp = FastMCP("job-copilot", instructions=INSTRUCTIONS)


def _con():
    con = db.connect()
    db.init(con)
    return con


# ------------------------------------------------------------------ context

@mcp.tool()
def get_run_context() -> dict:
    """Everything needed to start a run: settings, enabled searches, watchlist, masters,
    the cut-off date for new postings, and how many tailoring slots are left today."""
    con = _con()
    s = db.get_settings(con)
    last_ok = con.execute(
        "SELECT started_at FROM runs WHERE status='done' AND kind!='tailor' ORDER BY id DESC LIMIT 1").fetchone()
    # Only fresh postings: older ones are usually filled or already seen. Runs overlap on purpose.
    since = datetime.now(timezone.utc) - timedelta(days=int(s.get("max_posting_age_days") or 2))
    done_today = db.tailored_today(con)
    return {
        "settings": s,
        "since": since.replace(microsecond=0).isoformat(),
        "first_run": last_ok is None,
        "tailored_today": done_today,
        "cap_remaining": max(0, int(s["daily_cap"]) - done_today),
        "queued_by_user": con.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0],
        "searches": db.rows(con.execute("SELECT * FROM searches WHERE enabled=1 ORDER BY priority, id")),
        "watchlist": db.rows(con.execute("SELECT * FROM watchlist WHERE enabled=1 ORDER BY id")),
        "boards": db.rows(con.execute("SELECT * FROM boards WHERE enabled=1 ORDER BY id")),
        "masters": db.rows(con.execute("SELECT * FROM masters WHERE status!='archived' ORDER BY id")),
        "masters_waiting_import": db.rows(con.execute("SELECT * FROM masters WHERE status='waiting_import'")),
        "playbook": (db.APP_DIR / "RUN.md").read_text(encoding="utf-8") if (db.APP_DIR / "RUN.md").exists() else "",
        "paths": {
            "applications_host": str(db.APPLICATIONS),
            "applications_in_resume_matcher": db.CONTAINER_WORK,
            "masters_in_resume_matcher": db.CONTAINER_MASTERS,
        },
        "job_counts": {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")},
    }


@mcp.tool()
def get_tailor_context() -> dict:
    """Start here to tailor only the jobs the user queued (no searching, no scoring): the tailoring
    playbook, the settings it needs and the queue."""
    con = _con()
    s = db.get_settings(con)
    run_md = db.APP_DIR / "RUN.md"
    text = run_md.read_text(encoding="utf-8") if run_md.exists() else ""
    m = re.search(r"^## 4\. Tailor.*?(?=^## )", text, re.S | re.M)
    steps = m.group(0) if m else ""
    keys = ("profile_name", "cover_letter_enabled", "cover_letter_words", "cover_letter_tone", "standard_sentences",
            "work_authorization", "never_mention", "outreach_enabled", "outreach_words", "page_size",
            "claim_jd_skills", "hide_volume_counts")
    return {
        "playbook": "Tailor only what the user queued. start_run(kind='tailor') and report_progress(run_id, step) as you go.\n"
                    "Work through queued_by_user. After the last one call get_tailor_queue(queued_only=True) again and "
                    "keep going while it returns jobs you haven't tried; the user may add more while you work.\n"
                    "If one job fails, leave it queued, note why and continue. Do not search, score or add jobs.\n"
                    "End with finish_run(run_id, stats={tailored, failed}, log).\n\n" + steps,
        "settings": {k: s[k] for k in keys},
        "queued_by_user": get_tailor_queue(queued_only=True)["queued_by_user"],
    }


@mcp.tool()
def start_run(kind: str = "manual") -> dict:
    """Open a run record. kind: 'scheduled', 'manual' or 'tailor'."""
    con = _con()
    cur = con.execute("INSERT INTO runs(kind, started_at) VALUES (?, ?)", (kind, db.now()))
    con.commit()
    return {"run_id": cur.lastrowid}


@mcp.tool()
def report_progress(run_id: int, step: str) -> dict:
    """Show what the run is doing in the dashboard's status bar, e.g. 'Searching LinkedIn (Qatar)',
    'Scoring 12 jobs', 'Tailoring 3 of 8: Acme Corp SIEM Engineer'."""
    con = _con()
    con.execute("UPDATE runs SET step=? WHERE id=?", (step[:200], run_id))
    con.commit()
    return {"ok": True}


@mcp.tool()
def finish_run(run_id: int, stats: dict, log: str = "", status: str = "done") -> dict:
    """Close a run. stats keys shown in the dashboard: found, new, skipped, tailored
    (add any others you like, e.g. cost_usd, sources). status: 'done' or 'failed'."""
    con = _con()
    con.execute("UPDATE runs SET finished_at=?, status=?, stats=?, log=?, step='' WHERE id=?",
                (db.now(), status, json.dumps(stats), log, run_id))
    con.commit()
    return db.row(con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())


# ------------------------------------------------------------------- jobs

@mcp.tool()
def add_jobs(jobs: list[dict[str, Any]], run_id: int | None = None) -> dict:
    """Store postings found by a search. Each job: title, company (required); location, country,
    scope ('qatar' | 'gulf_remote' | 'remote'), work_mode ('onsite' | 'hybrid' | 'remote'),
    employment_type, url (listing), apply_url (direct application page if known), source
    ('linkedin', 'bayt', 'gulftalent', 'naukrigulf', 'indeed', 'workable', 'smartrecruiters',
    'company', 'watchlist', or the key of a board the user added), posted_at (ISO date), description (full text), salary_text,
    salary_qar_month (number, only if stated). Same company+title+country merges into one job."""
    con = _con()
    results = [db.add_job(con, j, run_id) for j in jobs]
    return {
        "created": sum(r["result"] == "created" for r in results),
        "merged": sum(r["result"] == "merged" for r in results),
        "rejected": sum(r["result"] == "rejected" for r in results),
        "results": results,
    }


@mcp.tool()
def list_jobs(status: str | None = None, eligibility: str | None = None, scope: str | None = None,
              unscored: bool = False, min_score: int | None = None, limit: int = 50,
              include_description: bool = False) -> list[dict]:
    """List jobs. status may be comma separated (new,queued,tailored,ready,applied,contacted,
    interviewing,offer,rejected,skipped). unscored=True returns jobs not yet scored."""
    con = _con()
    where, args = [], []
    if status:
        sts = status.split(",")
        where.append(f"status IN ({','.join('?' * len(sts))})")
        args += sts
    if eligibility:
        where.append("eligibility=?")
        args.append(eligibility)
    if scope:
        where.append("scope=?")
        args.append(scope)
    if unscored:
        where.append("fit_score IS NULL")
    if min_score is not None:
        where.append("fit_score>=?")
        args.append(min_score)
    cols = ("id, title, company, location, country, scope, work_mode, source, sources, posted_at, found_at,"
            " salary_text, salary_qar_month, eligibility, skip_reason, fit_score, master_id, status,"
            " apply_url, url, folder, follow_up_date")
    if include_description:
        cols += ", description"
    sql = f"SELECT {cols} FROM jobs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY COALESCE(fit_score, -1) DESC, found_at DESC LIMIT ?"
    return db.rows(con.execute(sql, (*args, limit)))


@mcp.tool()
def get_job(job_id: int) -> dict:
    """One job with its full description, documents, screening answers and history."""
    j = db.get_job(_con(), job_id)
    if not j:
        raise ValueError(f"No job {job_id}")
    return j


@mcp.tool()
def score_job(job_id: int, eligibility: str, fit_score: int, master_id: int, rationale: str,
              skip_reason: str = "", score_breakdown: dict | None = None) -> dict:
    """Record the assessment of a job.
    eligibility: 'apply' (you can legally take it), 'unclear' (remote, no restriction stated),
    'skip' (needs authorisation/residence elsewhere, nationals only, clearance, mandatory
    non-English language, or wrong field). Never skip or mark down a job for its stated pay.
    fit_score 0-100: skills overlap with the chosen master (largest share), title closeness,
    location (Qatar highest, then Gulf remote, then remote), freshness, direct apply route.
    master_id: which of the four master CVs fits best. skip jobs get status 'skipped'."""
    if eligibility not in db.ELIGIBILITY:
        raise ValueError(f"eligibility must be one of {db.ELIGIBILITY}")
    con = _con()
    fields = {"eligibility": eligibility, "fit_score": max(0, min(100, int(fit_score))),
              "master_id": master_id, "rationale": rationale, "skip_reason": skip_reason,
              "score_breakdown": score_breakdown or {}}
    j = db.get_job(con, job_id)
    if not j:
        raise ValueError(f"No job {job_id}")
    if j.get("location_priority") is None:
        fields["location_priority"] = db.location_priority(con, j["country"], j["work_mode"])
    if eligibility == "skip" and j["status"] == "new" and not j["override"]:
        fields["status"] = "skipped"
    return db.update_job(con, job_id, fields, event=f"scored {fields['fit_score']} ({eligibility})")


@mcp.tool()
def get_tailor_queue(queued_only: bool = False) -> dict:
    """Jobs to tailor now (queued_only=True leaves out the automatic ones): everything you queued by hand first (not counted against the cap),
    including re-tailor requests with the user's notes, then eligible jobs at or above the fit
    threshold, highest location priority first, up to today's remaining cap."""
    con = _con()
    s = db.get_settings(con)
    remaining = max(0, int(s["daily_cap"]) - db.tailored_today(con))
    queued = db.rows(con.execute(
        "SELECT id, title, company, scope, fit_score, master_id, tailor_notes, rm_resume_id AS previous_rm_resume_id"
        " FROM jobs WHERE status='queued' ORDER BY id"))
    auto = [] if queued_only else db.rows(con.execute(
        """SELECT id, title, company, scope, fit_score, master_id, tailor_notes FROM jobs
           WHERE status='new' AND eligibility='apply' AND fit_score>=?
           ORDER BY COALESCE(location_priority, 9), fit_score DESC, COALESCE(posted_at, found_at) DESC
           LIMIT ?""", (int(s["fit_threshold"]), remaining)))
    return {"cap_remaining": remaining, "queued_by_user": queued, "automatic": auto}


@mcp.tool()
def prepare_job_folder(job_id: int) -> dict:
    """Create the job's folder under the data folder's applications/ and return the file names and the
    matching paths inside Resume Matcher (use container_cv_path for export_resume_pdf)."""
    con = _con()
    j = db.get_job(con, job_id)
    if not j:
        raise ValueError(f"No job {job_id}")
    folder = j["folder"] or db.job_folder_name(j)
    (db.APPLICATIONS / folder).mkdir(parents=True, exist_ok=True)
    clean = lambda s: "".join(ch for ch in s if ch not in '/\\:*?"<>|').strip()[:60]
    name = db.file_prefix(con)
    cv = f"{name} - CV - {clean(j['company'])} - {clean(j['title'])}.pdf"
    cover = f"{name} - Cover Letter - {clean(j['company'])} - {clean(j['title'])}.pdf"
    if not j["folder"]:
        db.update_job(con, job_id, {"folder": folder})
    return {
        "folder": folder,
        "host_dir": str(db.APPLICATIONS / folder),
        "cv_file": cv,
        "cover_file": cover,
        "container_cv_path": f"{db.CONTAINER_WORK}/{folder}/{cv}",
        "container_cover_path": f"{db.CONTAINER_WORK}/{folder}/{cover}",
    }


def _job_master(con, job_id: int) -> tuple[dict, Path]:
    j = db.get_job(con, job_id)
    if not j:
        raise ValueError(f"No job {job_id}")
    m = j.get("master") or db.row(con.execute(
        "SELECT * FROM masters WHERE is_fallback=1 AND status!='archived'").fetchone())
    if not m:
        raise ValueError("This job has no master CV. Set master_id with score_job or update_job first.")
    path = db.DATA_ROOT / m["file_path"]
    if path.suffix.lower() != ".docx":
        raise ValueError(f"{path.name} isn't a Word .docx file, so use the Resume Matcher route in the playbook.")
    if not path.exists():
        raise ValueError(f"Master CV file is missing: {m['file_path']}")
    return j, path


def _keep_earlier(path: Path) -> None:
    if path.exists():
        keep = path.parent / "earlier versions"
        keep.mkdir(exist_ok=True)
        shutil.move(str(path), str(keep / f"{datetime.now():%Y-%m-%d %H%M%S} {path.name}"))


@mcp.tool()
def get_cv_outline(job_id: int) -> dict:
    """The master CV for this job, paragraph by paragraph: id, kind, text. Editable kinds: headline, profile,
    competencies, bullet, skills. Everything else (name, employers, titles, dates,
    certifications, education, headings) is locked. Also returns the posting and the user's notes."""
    j, path = _job_master(_con(), job_id)
    return {
        "title": j["title"], "company": j["company"], "description": j["description"],
        "country": j["country"], "work_mode": j["work_mode"], "apply_url": j["apply_url"],
        "tailor_notes": j["tailor_notes"], "master": path.name,
        "paragraphs": [{k: b[k] for k in ("id", "kind", "section", "text")} for b in cv.outline(path)],
    }


@mcp.tool()
def build_tailored_cv(job_id: int, edits: dict[str, str], orders: list[list[str]] | None = None,
                      platforms: list[str] | None = None, concepts: list[str] | None = None,
                      keywords: list[str] | None = None) -> dict:
    """Make the tailored CV (Word and PDF) as a copy of the master, so it looks exactly like it.
    edits: {paragraph id: new text}. orders: lists of ids in their new order; each must hold every
    bullet of one block, every skills line, or every group heading under one employer (a group
    brings its bullets).
    keywords: every skill, tool, duty and qualification term the posting uses, word for word. The
    result says which the CV now contains. Call again with better edits while any you can support
    is missing.
    platforms / concepts: cybersecurity tools / subjects the posting names, word for word, that the
    master lacks; the owner vouches for them. Platforms get their own skills line. Both may be used in
    the headline, profile and competencies, never in bullets.
    Refused: dropped results, new numbers, counts of alerts, findings, rules and the like, unsupported
    names, credentials, locked paragraphs, text too long. Fix what the error names and call again."""
    con = _con()
    j, master = _job_master(con, job_id)
    s = db.get_settings(con)
    jd = j["description"]
    if not jd.strip():
        raise ValueError("There is no posting text to tailor to. Get the full posting and save it with update_job first.")
    if (platforms or concepts) and not s["claim_jd_skills"]:
        raise cv.PlanError("Adding skills from the posting is switched off in Settings")
    if len(keywords or []) < 5:
        raise cv.PlanError("keywords: list every term the posting uses (at least 5)")
    strange = cv.coverage(jd, keywords)["missing"]
    if strange:
        raise cv.PlanError(f"keywords not in the posting: {strange}")
    info = prepare_job_folder(job_id)
    folder = db.APPLICATIONS / info["folder"]
    stem = info["cv_file"][:-4]
    work = folder / ".building.docx"
    try:
        cv.build(master, {"edits": edits, "orders": orders or [], "platforms": platforms or [], "concepts": concepts or []},
                 work, banned_source=jd, never_mention=s["never_mention"], hide_volume=s["hide_volume_counts"])
        pdf, pages = cv.to_pdf(work)
        own = cv.page_count(master)
        # The added-skills line may need a little room: one extra page, within the owner's page target.
        limit = max(own, min(own + 1, int(s["page_target"])))
        if pages > limit:
            raise cv.PlanError(f"The CV grew to {pages} pages (at most {limit}). Shorten some edits.")
        mine = cv.text_of(master)
        before, after = cv.coverage(mine, keywords), cv.coverage(cv.text_of(work), keywords)
        for src, name in ((work, f"{stem}.docx"), (pdf, f"{stem}.pdf")):
            _keep_earlier(folder / name)
            src.replace(folder / name)
    finally:
        for leftover in (work, folder / ".building.pdf"):
            leftover.unlink(missing_ok=True)
    added = [x for x in dict.fromkeys([*(platforms or []), *(concepts or [])]) if not cv.has_term(mine, x)]
    db.update_job(con, job_id, {"ats": {"before": before["percent"], "after": after["percent"],
                                        "missing": after["missing"], "added": added}})
    return {"cv_file": f"{stem}.pdf", "word_file": f"{stem}.docx", "pages": pages, "master_pages": own,
            "edited": len(edits), "match_before": before["percent"], "match_after": after["percent"],
            "missing": after["missing"], "added_on_owners_word": added}


@mcp.tool()
def build_cover_letter(job_id: int, text: str) -> dict:
    """Make the cover letter (Word and PDF) under the master CV's name and contact block.
    text: the whole letter, paragraphs separated by blank lines, from greeting to name."""
    con = _con()
    _, master = _job_master(con, job_id)
    cv.check_never(text, db.get_settings(con)["never_mention"])
    info = prepare_job_folder(job_id)
    folder = db.APPLICATIONS / info["folder"]
    stem = info["cover_file"][:-4]
    work = folder / ".building.docx"
    try:
        cv.cover_letter(master, text, work)
        pdf, pages = cv.to_pdf(work)
        if pages > 1:
            raise cv.PlanError("The letter runs past one page. Shorten it.")
        for src, name in ((work, f"{stem}.docx"), (pdf, f"{stem}.pdf")):
            _keep_earlier(folder / name)
            src.replace(folder / name)
    finally:
        for leftover in (work, folder / ".building.pdf"):
            leftover.unlink(missing_ok=True)
    return {"cover_file": f"{stem}.pdf", "pages": pages}


@mcp.tool()
def render_cover_letter_pdf(job_id: int, rm_resume_id: str, page_size: str = "A4") -> dict:
    """Render the cover letter stored on a tailored resume (set_cover_letter in Resume Matcher)
    to PDF in the job's folder. Call prepare_job_folder first."""
    con = _con()
    j = db.get_job(con, job_id)
    if not j or not j["folder"]:
        raise ValueError("Call prepare_job_folder first")
    info = prepare_job_folder(job_id)
    base = db.get_settings(con)["resume_matcher_url"]
    r = httpx.get(f"{base}/api/v1/resumes/{rm_resume_id}/cover-letter/pdf",
                  params={"pageSize": page_size}, timeout=120,
                  # Resume Matcher only answers to localhost, not to its container name.
                  headers={"Host": "localhost:3000"})
    if r.status_code != 200:
        raise RuntimeError(f"Resume Matcher returned {r.status_code}: {r.text[:300]}")
    path = db.APPLICATIONS / info["folder"] / info["cover_file"]
    path.write_bytes(r.content)
    return {"path": str(path), "bytes": len(r.content)}


def _pdf_name(folder: Path, name: str) -> str:
    """The PDF to record for a file name: Word names are swapped for the PDF made with them."""
    pdf = Path(name).with_suffix(".pdf").name
    if not (folder / pdf).is_file():
        raise ValueError(f"PDF not found: {folder / pdf}")
    return pdf


@mcp.tool()
def save_tailoring(job_id: int, cv_file: str, cover_letter: str = "", cover_file: str = "",
                   rm_job_id: str = "", rm_resume_id: str = "",
                   screening: list[dict[str, Any]] | None = None, outreach: str = "",
                   notes: str = "") -> dict:
    """Record a finished tailoring and move the job to 'tailored' for the user's review.
    cv_file / cover_file: the PDF names inside the job folder (cv_file from build_tailored_cv, not
    its word_file, and cover_file from build_cover_letter). rm_job_id / rm_resume_id only for the Resume Matcher route.
    screening: [{question, answer, answer_id?, needs_review: bool}] for questions this
    application is known to ask. Also writes answers.md and cover-letter.md into the folder."""
    con = _con()
    j = db.get_job(con, job_id)
    if not j or not j["folder"]:
        raise ValueError("Call prepare_job_folder first")
    folder = db.APPLICATIONS / j["folder"]
    cv_file = _pdf_name(folder, cv_file)
    cover_file = _pdf_name(folder, cover_file) if cover_file else ""
    screening = screening or []
    (folder / "cover-letter.md").write_text(cover_letter.strip() + "\n", encoding="utf-8")
    lines = [f"# {j['title']} · {j['company']}", "", f"Apply: {j['apply_url'] or j['url']}", ""]
    for s in screening:
        flag = "  (check this)" if s.get("needs_review") else ""
        lines += [f"**{s.get('question', '')}**{flag}", "", s.get("answer", ""), ""]
    if outreach:
        lines += ["## Message to the hiring manager", "", outreach, ""]
    (folder / "answers.md").write_text("\n".join(lines), encoding="utf-8")
    fields = {"cv_file": cv_file, "cover_file": cover_file, "cover_letter": cover_letter, "screening": screening,
              "outreach": outreach, "tailored_at": db.now(), "status": "tailored"}
    if rm_resume_id:
        fields.update(rm_job_id=rm_job_id, rm_resume_id=rm_resume_id)
    if notes:
        fields["notes"] = (j["notes"] + "\n" + notes).strip()
    return db.update_job(con, job_id, fields, event="tailored")


@mcp.tool()
def get_application_form(job_id: int) -> dict:
    """Read the employer's application form for a tailored job (Greenhouse, Ashby, Lever) and
    pre-fill what the app can: the CV and cover letter, answer-bank matches and demographic
    defaults. Returns the fields and to_fill: the ones for you to answer with
    save_application_form. action 'prepare' or 'browser' means there is no form to fill now."""
    return review.fetch_form(_con(), job_id)


@mcp.tool()
def save_application_form(job_id: int, answers: list[dict[str, Any]]) -> dict:
    """Answer questions on a job's application form: [{key, answer, source, check}].
    source: 'profile' (name, email, phone, links from the CV header), 'bank' (an approved
    answer-bank entry), 'cv' (stated in the CV) or 'drafted' (your own wording). Drafted answers
    are marked 'check this' for the owner. Choice answers must be one of the field's options;
    multiselect answers are lists. Consent questions are the owner's: don't answer them.
    Facts must be true: if the CV and answer bank don't say, draft and leave it for the owner."""
    return review.fill(_con(), job_id, answers)


@mcp.tool()
def update_job(job_id: int, fields: dict[str, Any], event: str = "") -> dict:
    """Change a job: status, notes, follow_up_date (YYYY-MM-DD), apply_url, prefill_status
    ('prefilled', 'needs account', 'captcha', 'failed: ...'), outreach, screening, eligibility,
    description, etc. Use event to log what happened, e.g. 'prefilled in Chrome'."""
    return db.update_job(_con(), job_id, fields, event=event or None)


# ----------------------------------------------------------------- answers

@mcp.tool()
def list_answers(category: str | None = None, status: str | None = None,
                 search: str | None = None) -> list[dict]:
    """The answer bank. status: 'approved' or 'needs_review'. Only approved answers may be
    entered into a form without flagging them to the user."""
    con = _con()
    where, args = [], []
    if category:
        where.append("category=?")
        args.append(category)
    if status:
        where.append("status=?")
        args.append(status)
    if search:
        where.append("(question LIKE ? OR answer LIKE ?)")
        args += [f"%{search}%"] * 2
    sql = "SELECT id, category, question, answer, source, status, notes FROM answers"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return db.rows(con.execute(sql + " ORDER BY category, id", args))


@mcp.tool()
def save_answer(question: str, answer: str, category: str = "Other", source: str = "drafted",
                status: str = "needs_review", notes: str = "", answer_id: int | None = None) -> dict:
    """Add or update an answer. Answers you draft stay 'needs_review' until the user approves
    them in the dashboard. source: cv | jobcopilot | drafted | you."""
    con = _con()
    if answer_id:
        con.execute("UPDATE answers SET question=?, answer=?, category=?, source=?, status=?, notes=?,"
                    " updated_at=? WHERE id=?",
                    (question, answer, category, source, status, notes, db.now(), answer_id))
    else:
        dup = con.execute("SELECT id FROM answers WHERE lower(question)=lower(?)", (question,)).fetchone()
        if dup:
            return {"exists": True, "id": dup[0], "note": "Same question already in the bank; pass answer_id to update it."}
        cur = con.execute("INSERT INTO answers(category, question, answer, source, status, notes, updated_at)"
                          " VALUES (?,?,?,?,?,?,?)",
                          (category, question, answer, source, status, notes, db.now()))
        answer_id = cur.lastrowid
    con.commit()
    return db.row(con.execute("SELECT * FROM answers WHERE id=?", (answer_id,)).fetchone())


# --------------------------------------------------------- masters/watchlist

@mcp.tool()
def set_master_resume_id(master_id: int, rm_resume_id: str) -> dict:
    """Link a master CV to its structured master in Resume Matcher and mark it ready. Import a
    waiting master with extract_document_text('/masters/<file_path>') then create_master_resume.
    If it replaces an older master, the older one is archived."""
    con = _con()
    con.execute("UPDATE masters SET rm_resume_id=?, status='ready' WHERE id=?", (rm_resume_id, master_id))
    old = con.execute("SELECT replaces_id FROM masters WHERE id=?", (master_id,)).fetchone()
    if old and old[0]:
        was_fallback = con.execute("SELECT is_fallback FROM masters WHERE id=?", (old[0],)).fetchone()[0]
        con.execute("UPDATE masters SET status='archived', is_fallback=0 WHERE id=?", (old[0],))
        if was_fallback:
            con.execute("UPDATE masters SET is_fallback=1 WHERE id=?", (master_id,))
    con.commit()
    return db.row(con.execute("SELECT * FROM masters WHERE id=?", (master_id,)).fetchone())


@mcp.tool()
def update_watchlist(watch_id: int, careers_url: str | None = None, ats: str | None = None,
                     notes: str | None = None, mark_checked: bool = False, ats_slug: str | None = None,
                     status: str | None = None) -> dict:
    """Record what you learned about a watchlist employer: careers_url, ats (ashby, greenhouse,
    lever, workable, smartrecruiters, oracle, successfactors, workday, avature, ...), notes (one
    line on how to read it), mark_checked. If the board turns out to be on one of the five public
    systems, set ats, ats_slug (the board name in its address) and status='confirmed': the app then
    checks it itself on every run. status: new | found | confirmed | needs_run | error."""
    con = _con()
    if ats_slug is not None and ats_slug and not ats_mod.valid_slug(ats_slug):
        raise ValueError("ats_slug must be the board name from the address, e.g. 'supabase'")
    if status is not None and status not in db.WATCH_STATUSES:
        raise ValueError(f"status must be one of {db.WATCH_STATUSES}")
    vals = {k: v for k, v in {"careers_url": careers_url, "ats": ats, "notes": notes, "ats_slug": ats_slug,
                              "status": status}.items() if v is not None}
    if mark_checked:
        vals["last_checked"] = db.now()
    if vals:
        con.execute(f"UPDATE watchlist SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?",
                    (*vals.values(), watch_id))
        con.commit()
    return db.row(con.execute("SELECT * FROM watchlist WHERE id=?", (watch_id,)).fetchone())


@mcp.tool()
def add_watchlist_companies(lines: list[str]) -> dict:
    """Add companies to the watchlist, one per line: a name ('Supabase') or a web address
    (jobs.ashbyhq.com/supabase, careers.example.com). Ones already on the list are skipped.
    Known board addresses are confirmed at once; names are looked up on the next
    check_watchlist_boards call or by the dashboard."""
    con = _con()
    r = watch.add_companies(con, lines)
    new = [i for i in r["added"] if watch._row(con, i)["status"] == "new"]
    for wid in new:
        watch.find_board(con, wid)
    r["rows"] = [watch._row(con, i) for i in r["added"]]
    return r


@mcp.tool()
def check_watchlist_boards(watch_ids: list[int] | None = None) -> dict:
    """Read every confirmed watchlist board on Ashby, Greenhouse, Lever, Workable and
    SmartRecruiters and add the matching jobs (title matches a search keyword or a security term;
    in Qatar, or remote and open to the Gulf or EMEA). Call it first in every run: these boards
    then need no searching. Returns counts and the rows still marked needs_run for you to read."""
    con = _con()
    r = watch.check(con, watch_ids)
    r["needs_run"] = db.rows(con.execute(
        "SELECT id, company, careers_url, ats, notes FROM watchlist WHERE enabled=1 AND status IN ('needs_run','error','new','found') ORDER BY id"))
    return r


@mcp.tool()
def update_board(board_id: int, result: str) -> dict:
    """Record a check of a job board the user added. result: one short line the user will read, e.g.
    '12 postings, 3 relevant' or 'Needs sign-in, nothing read'."""
    con = _con()
    con.execute("UPDATE boards SET last_checked=?, last_result=? WHERE id=?", (db.now(), result[:200], board_id))
    con.commit()
    b = db.row(con.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone())
    if not b:
        raise ValueError(f"No board {board_id}")
    return b


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
