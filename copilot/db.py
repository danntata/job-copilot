"""SQLite storage shared by the dashboard and Claude's connector.

Everything personal lives in the data folder (JC_DATA_DIR), never in this code:

    <data folder>/
      copilot-data/copilot.db    jobs, searches, answers, settings, runs
      copilot-data/backups/      backup files
      copilot-data/logs/         run logs
      masters/                   master CVs uploaded through the dashboard
      applications/              one folder per tailored application
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(os.environ.get("JC_DATA_DIR") or APP_DIR.parent).resolve()
DATA_DIR = DATA_ROOT / "copilot-data"
DB_PATH = DATA_DIR / "copilot.db"
BACKUPS = DATA_DIR / "backups"
LOGS = DATA_DIR / "logs"
APPLICATIONS = DATA_ROOT / "applications"
MASTERS_DIR = DATA_ROOT / "masters"
CONTAINER_WORK = "/work"         # applications/ as Resume Matcher sees it
CONTAINER_MASTERS = "/masters"   # the data folder as Resume Matcher sees it (read-only)

STATUSES = [
    "new", "queued", "tailored", "ready", "applied", "contacted",
    "interviewing", "offer", "rejected", "skipped",
]
ELIGIBILITY = ["apply", "unclear", "skip"]
WORK_MODES = ["onsite", "hybrid", "remote"]
ANYWHERE = "Anywhere"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS masters (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    track TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,        -- relative to the data folder
    rm_resume_id TEXT,              -- the structured master in Resume Matcher
    used_for TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    title_group TEXT NOT NULL DEFAULT '',
    scopes TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    priority INTEGER NOT NULL DEFAULT 2,
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL,
    sector TEXT NOT NULL DEFAULT '',
    careers_url TEXT NOT NULL DEFAULT '',
    ats TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_checked TEXT,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS boards (   -- job boards the user added
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,       -- what searches.sources and jobs.source hold; never changes
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    search_url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_checked TEXT,
    last_result TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'remote',
    work_mode TEXT NOT NULL DEFAULT '',
    employment_type TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    apply_url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL DEFAULT '[]',
    posted_at TEXT,
    found_at TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    salary_text TEXT NOT NULL DEFAULT '',
    salary_qar_month INTEGER,
    eligibility TEXT,
    skip_reason TEXT NOT NULL DEFAULT '',
    fit_score INTEGER,
    score_breakdown TEXT NOT NULL DEFAULT '{}',
    rationale TEXT NOT NULL DEFAULT '',
    master_id INTEGER REFERENCES masters(id),
    status TEXT NOT NULL DEFAULT 'new',
    override INTEGER NOT NULL DEFAULT 0,
    rm_job_id TEXT,
    rm_resume_id TEXT,
    folder TEXT NOT NULL DEFAULT '',
    cv_file TEXT NOT NULL DEFAULT '',
    cover_file TEXT NOT NULL DEFAULT '',
    cover_letter TEXT NOT NULL DEFAULT '',
    screening TEXT NOT NULL DEFAULT '[]',
    outreach TEXT NOT NULL DEFAULT '',
    prefill_status TEXT NOT NULL DEFAULT '',
    tailored_at TEXT,
    applied_at TEXT,
    follow_up_date TEXT,
    notes TEXT NOT NULL DEFAULT '',
    run_id INTEGER,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_score ON jobs(fit_score);
CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL DEFAULT 'Other',
    question TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'questionnaire',
    status TEXT NOT NULL DEFAULT 'needs_review',
    core INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'scheduled',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    stats TEXT NOT NULL DEFAULT '{}',
    log TEXT NOT NULL DEFAULT ''
);
"""

# Columns added after the first version; added to older databases on start.
MIGRATIONS = {
    "searches": {"locations": "TEXT NOT NULL DEFAULT '[]'"},
    "masters": {
        "status": "TEXT NOT NULL DEFAULT 'ready'",      # waiting_import | ready | archived
        "title_groups": "TEXT NOT NULL DEFAULT '[]'",
        "locations": "TEXT NOT NULL DEFAULT '[]'",
        "is_fallback": "INTEGER NOT NULL DEFAULT 0",
        "replaces_id": "INTEGER",
        "uploaded_at": "TEXT",
        "notes": "TEXT NOT NULL DEFAULT ''",
    },
    "jobs": {
        "tailor_notes": "TEXT NOT NULL DEFAULT ''",
        "location_priority": "INTEGER",
        "ats": "TEXT NOT NULL DEFAULT '{}'",     # keyword match of the tailored CV
        "form": "TEXT",                           # the employer's application form (see forms.py)
        "approved_hash": "TEXT NOT NULL DEFAULT ''",
        "submit_status": "TEXT NOT NULL DEFAULT ''",   # queued | submitting | needs_you | submitted | failed
        "submit_note": "TEXT NOT NULL DEFAULT ''",
        "submitted_at": "TEXT",
    },
    "runs": {"step": "TEXT NOT NULL DEFAULT ''"},
    "watchlist": {
        "ats_slug": "TEXT NOT NULL DEFAULT ''",      # board name on a public job system (see ats.py)
        "ats_region": "TEXT NOT NULL DEFAULT ''",    # 'eu' for Lever's EU host
        "status": "TEXT NOT NULL DEFAULT ''",        # new | found | confirmed | needs_run | error
        "candidate": "TEXT",                         # board found from the name, waiting for the owner
        "last_found": "INTEGER",                     # jobs kept by the last check
        "last_error": "TEXT NOT NULL DEFAULT ''",
    },
}
WATCH_STATUSES = ["new", "found", "confirmed", "needs_run", "error"]

GULF = ["United Arab Emirates", "Saudi Arabia", "Bahrain", "Kuwait", "Oman"]

DEFAULT_SETTINGS = {
    # Profile
    "profile_name": "",                     # used in file names: "<name> - CV - <company> - <role>.pdf"
    # Pace
    "daily_cap": 15,
    "fit_threshold": 70,
    "run_times": ["07:00", "17:00"],
    "schedule_enabled": False,
    "auto_tailor": True,                    # start tailoring as soon as a job is queued
    "timezone": "Asia/Qatar",
    "max_posting_age_days": 2,              # only find jobs posted within this many days
    "remote_only": False,                   # only remote jobs that can be done from where the owner lives
    # Filters
    "gulf_min_salary_qar_month": None,
    "remote_min_salary_usd_year": None,
    "languages": ["English"],
    "work_authorization": [],
    "location_presets": {
        "Gulf (remote)": [{"country": c, "modes": ["remote"], "priority": 2} for c in GULF],
        "Anywhere (remote)": [{"country": ANYWHERE, "modes": ["remote"], "priority": 3}],
    },
    # Tailoring
    "cv_template": "swiss-single",
    "cv_font_size": 2,
    "page_size": "A4",
    "page_target": 2,
    "cover_letter_enabled": True,
    "cover_letter_words": 250,
    "cover_letter_tone": "direct",
    "standard_sentences": {"local_roles": "", "remote_roles": ""},
    "never_mention": [],
    "claim_jd_skills": True,                # add skills a posting asks for on the owner's word
    "hide_volume_counts": True,             # leave counts of alerts, findings, rules... out of CVs
    "outreach_enabled": True,
    "outreach_words": 90,
    # Services
    "resume_matcher_url": os.environ.get("RESUME_MATCHER_URL", "http://localhost:3100"),
    "resume_matcher_public_url": os.environ.get("RESUME_MATCHER_PUBLIC_URL", "http://localhost:3100"),
    "max_pages": 2,
    "pdf_template": "swiss-single",
}
# Settings that always come from the environment, not the database.
ENV_SETTINGS = {"resume_matcher_url", "resume_matcher_public_url"}


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


JSON_FIELDS = {"scopes", "keywords", "sources", "score_breakdown", "screening", "stats", "ats",
               "locations", "title_groups", "candidate", "form"}


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_FIELDS & d.keys():
        try:
            d[k] = json.loads(d[k]) if d[k] else None
        except (TypeError, json.JSONDecodeError):
            pass
    return d


def rows(rs) -> list[dict]:
    return [row(r) for r in rs]


# ----------------------------------------------------------------- settings

def get_settings(con) -> dict:
    s = dict(DEFAULT_SETTINGS)
    for r in con.execute("SELECT key, value FROM settings"):
        if r["key"] in DEFAULT_SETTINGS and r["key"] not in ENV_SETTINGS:
            s[r["key"]] = json.loads(r["value"])
    s["max_pages"] = s["page_target"]
    s["pdf_template"] = s["cv_template"]
    return s


def set_settings(con, values: dict) -> dict:
    for k, v in values.items():
        if k not in DEFAULT_SETTINGS or k in ENV_SETTINGS:
            raise ValueError(f"Unknown or read-only setting: {k}")
        con.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (k, json.dumps(v)),
        )
    con.commit()
    return get_settings(con)


def file_prefix(con) -> str:
    name = get_settings(con).get("profile_name") or "Candidate"
    return re.sub(r'[/\\:*?"<>|]', "", name).strip() or "Candidate"


# ---------------------------------------------------------------- locations

def norm_country(c: str) -> str:
    c = (c or "").strip()
    aliases = {"uae": "United Arab Emirates", "ksa": "Saudi Arabia", "uk": "United Kingdom",
               "usa": "United States", "us": "United States", "worldwide": ANYWHERE,
               "anywhere": ANYWHERE, "remote": ANYWHERE}
    return aliases.get(c.lower(), c)


def location_priority(con, country: str, work_mode: str) -> int | None:
    """Best (lowest) priority of any enabled search location that accepts this job."""
    country = norm_country(country)
    mode = (work_mode or "").lower()
    best = None
    for (locs,) in con.execute("SELECT locations FROM searches WHERE enabled=1"):
        for loc in json.loads(locs or "[]"):
            lc = norm_country(loc.get("country", ""))
            modes = [m.lower() for m in loc.get("modes", [])]
            country_ok = lc == ANYWHERE or lc.lower() == country.lower()
            mode_ok = not mode or mode in modes or (lc == ANYWHERE and mode == "remote")
            if lc == ANYWHERE and mode and mode != "remote":
                mode_ok = False
            if country_ok and mode_ok:
                p = int(loc.get("priority", 2))
                best = p if best is None else min(best, p)
    return best


def scope_label(country: str, work_mode: str) -> str:
    country = norm_country(country)
    if (work_mode or "").lower() == "remote":
        return f"{country} · remote" if country and country != ANYWHERE else "Remote"
    return country or "Unknown"


# -------------------------------------------------------------------- jobs

def _norm(s: str, company: bool = False) -> str:
    s = (s or "").lower()
    if company:  # "Qatar Islamic Bank (QIB) Q.P.S.C." and "Qatar Islamic Bank" are one employer
        s = re.sub(r"\b(llc|w\.?l\.?l|ltd|limited|inc|plc|q\.?p\.?s\.?c|qpsc|qsc|group|company|co)\b", " ", s)
        s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def dedupe_key(title: str, company: str, country: str) -> str:
    # Titles keep their brackets: "Network Security Engineer (ADC)" is a different role.
    return f"{_norm(company, company=True)}|{_norm(title)}|{_norm(country)}"


BUILT_IN_SOURCES = {"linkedin", "bayt", "gulftalent", "naukrigulf", "indeed", "workable", "smartrecruiters",
                    "remote_boards", "watchlist", "company", "greenhouse", "lever", "ashby"}
SOURCE_RANK = {"company": 0, "watchlist": 0, "greenhouse": 0, "lever": 0, "ashby": 0,
               "workable": 1, "smartrecruiters": 1, "bayt": 2, "gulftalent": 2,
               "naukrigulf": 2, "indeed": 3, "linkedin": 4}


def add_job(con, job: dict, run_id: int | None = None) -> dict:
    """Insert a job, or merge it into an existing one with the same company, title and country."""
    title = (job.get("title") or "").strip()
    company = (job.get("company") or "").strip()
    if not title or not company:
        return {"result": "rejected", "reason": "title and company are required"}
    country = norm_country(job.get("country", ""))
    key = dedupe_key(title, company, country)
    existing = con.execute("SELECT * FROM jobs WHERE dedupe_key=?", (key,)).fetchone()
    source = (job.get("source") or "").lower()
    ts = now()
    if existing:
        ex = row(existing)
        sources = sorted(set((ex["sources"] or []) + ([source] if source else [])))
        updates = {"sources": json.dumps(sources), "updated_at": ts}
        if source and SOURCE_RANK.get(source, 5) < SOURCE_RANK.get(ex["source"], 5):
            updates["source"] = source
            if job.get("apply_url") or job.get("url"):
                updates["apply_url"] = job.get("apply_url") or job.get("url")
        if len(job.get("description") or "") > len(ex["description"] or ""):
            updates["description"] = job["description"]
        for f in ("salary_text", "work_mode", "employment_type", "posted_at", "location"):
            if job.get(f) and not ex.get(f):
                updates[f] = job[f]
        if job.get("salary_qar_month") and not ex.get("salary_qar_month"):
            updates["salary_qar_month"] = int(job["salary_qar_month"])
        sets = ", ".join(f"{k}=?" for k in updates)
        con.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*updates.values(), ex["id"]))
        con.commit()
        return {"result": "merged", "id": ex["id"]}
    mode = (job.get("work_mode") or "").lower()
    prio = location_priority(con, country, mode)
    cur = con.execute(
        """INSERT INTO jobs (dedupe_key, title, company, location, country, scope, work_mode,
           employment_type, url, apply_url, source, sources, posted_at, found_at, description,
           salary_text, salary_qar_month, status, run_id, updated_at, location_priority)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'new', ?, ?, ?)""",
        (key, title, company, job.get("location", ""), country,
         job.get("scope") or scope_label(country, mode), mode, job.get("employment_type", ""),
         job.get("url", ""), job.get("apply_url") or job.get("url", ""), source,
         json.dumps([source] if source else []), job.get("posted_at"), ts, job.get("description", ""),
         job.get("salary_text", ""), int(job["salary_qar_month"]) if job.get("salary_qar_month") else None,
         run_id, ts, prio),
    )
    con.commit()
    log_event(con, cur.lastrowid, "found", source)
    return {"result": "created", "id": cur.lastrowid, "location_priority": prio}


def log_event(con, job_id: int, event: str, detail: str = "") -> None:
    con.execute("INSERT INTO job_events(job_id, at, event, detail) VALUES (?,?,?,?)",
                (job_id, now(), event, detail))
    con.commit()


JOB_EDITABLE = {
    "status", "notes", "follow_up_date", "apply_url", "eligibility", "skip_reason",
    "fit_score", "score_breakdown", "rationale", "master_id", "rm_job_id", "rm_resume_id",
    "folder", "cv_file", "cover_file", "cover_letter", "screening", "outreach",
    "prefill_status", "tailored_at", "applied_at", "override", "description", "salary_text",
    "salary_qar_month", "work_mode", "location", "country", "scope", "tailor_notes",
    "location_priority", "ats", "form", "approved_hash", "submit_status", "submit_note", "submitted_at",
}


def update_job(con, job_id: int, fields: dict, event: str | None = None) -> dict:
    bad = set(fields) - JOB_EDITABLE
    if bad:
        raise ValueError(f"Fields not editable: {sorted(bad)}")
    if "status" in fields and fields["status"] not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    if "eligibility" in fields and fields["eligibility"] not in ELIGIBILITY + [None]:
        raise ValueError(f"eligibility must be one of {ELIGIBILITY}")
    before = row(con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
    if not before:
        raise ValueError(f"No job {job_id}")
    vals = {k: (json.dumps(v) if k in JSON_FIELDS and not isinstance(v, str) else v)
            for k, v in fields.items()}
    if fields.get("status") == "applied" and not before.get("applied_at"):
        vals["applied_at"] = now()
    vals["updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in vals)
    con.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*vals.values(), job_id))
    con.commit()
    if "status" in fields and fields["status"] != before["status"]:
        log_event(con, job_id, "status", f"{before['status']} → {fields['status']}")
    if event:
        log_event(con, job_id, event)
    return get_job(con, job_id)


def get_job(con, job_id: int) -> dict | None:
    j = row(con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
    if j:
        j["events"] = rows(con.execute(
            "SELECT at, event, detail FROM job_events WHERE job_id=? ORDER BY id", (job_id,)))
        if j.get("master_id"):
            j["master"] = row(con.execute("SELECT * FROM masters WHERE id=?", (j["master_id"],)).fetchone())
    return j


def tailored_today(con, tz_offset_hours: int = 3) -> int:
    """Jobs tailored since local midnight, excluding ones queued by hand."""
    local = datetime.now(timezone.utc).timestamp() + tz_offset_hours * 3600
    midnight_local = local - (local % 86400)
    start = datetime.fromtimestamp(midnight_local - tz_offset_hours * 3600, timezone.utc)
    return con.execute(
        """SELECT COUNT(*) FROM jobs j WHERE j.tailored_at >= ? AND NOT EXISTS (
             SELECT 1 FROM job_events e WHERE e.job_id=j.id AND e.event IN ('queued by you','re-tailor requested'))""",
        (start.replace(microsecond=0).isoformat(),),
    ).fetchone()[0]


def job_folder_name(job: dict) -> str:
    date = (job.get("found_at") or now())[:10]
    clean = lambda s: re.sub(r"[^\w\s&.,()+-]", "", s).strip()[:60]
    return f"{date} {clean(job['company'])} - {clean(job['title'])}"


# --------------------------------------------------------------- seeding
# A fresh install starts with no personal data: no masters, searches or watchlist,
# and a questionnaire of common form questions with empty answers.

QUESTIONNAIRE = [
    ("Right to work", "Are you legally authorised to work in the country where the job is based?"),
    ("Right to work", "Will you now or in the future require visa sponsorship?"),
    ("Right to work", "What is your current visa or residence status?"),
    ("Nationality", "What is your nationality?"),
    ("Location", "Where are you currently located?"),
    ("Work arrangement", "Are you willing to work on-site or hybrid?"),
    ("Work arrangement", "Are you willing to relocate?"),
    ("Notice period", "What is your notice period or earliest start date?"),
    ("Salary", "What is your expected salary for roles in your home country?"),
    ("Salary", "What is your expected annual salary for remote roles (USD)?"),
    ("Experience", "How many years of total professional experience do you have?"),
    ("Experience", "What is your current or most recent job title and employer?"),
    ("Education", "What is your highest level of education?"),
    ("Certifications", "Which professional certifications do you hold?"),
    ("Languages", "Which languages do you speak?"),
    ("Contact", "LinkedIn profile URL"),
    ("Contact", "Portfolio or GitHub URL"),
    ("Security clearance", "Do you hold a government security clearance?"),
    ("References", "Professional references"),
]
DEMOGRAPHICS = ["Gender", "Do you have a disability?", "Race or ethnicity", "Veteran status"]


def _migrate(con) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, ddl in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    # Searches from the first version used three fixed scopes; turn them into locations.
    legacy = {"qatar": [{"country": "Qatar", "modes": WORK_MODES, "priority": 1}],
              "gulf_remote": [{"country": c, "modes": ["remote"], "priority": 2} for c in GULF],
              "remote": [{"country": ANYWHERE, "modes": ["remote"], "priority": 3}]}
    for r in con.execute("SELECT id, scopes FROM searches WHERE locations='[]'").fetchall():
        locs = [l for s in json.loads(r["scopes"] or "[]") for l in legacy.get(s, [])]
        if locs:
            con.execute("UPDATE searches SET locations=? WHERE id=?", (json.dumps(locs), r["id"]))
    prio = {"qatar": 1, "gulf_remote": 2, "remote": 3}
    for scope, p in prio.items():
        con.execute("UPDATE jobs SET location_priority=? WHERE scope=? AND location_priority IS NULL", (p, scope))
    con.execute("UPDATE jobs SET scope='Qatar' WHERE scope='qatar'")
    con.execute("UPDATE jobs SET scope='Gulf · remote' WHERE scope='gulf_remote'")
    con.execute("UPDATE jobs SET scope='Remote' WHERE scope='remote'")
    con.execute("UPDATE masters SET status='waiting_import' WHERE rm_resume_id IS NULL AND status='ready'")
    # Watchlist rows from before boards were read by the app: a known board address is confirmed.
    from . import ats
    for r in con.execute("SELECT id, careers_url FROM watchlist WHERE status=''").fetchall():
        p = ats.parse_line(r["careers_url"] or "")
        if p["ats"]:
            con.execute("UPDATE watchlist SET status='confirmed', ats=?, ats_slug=?, ats_region=? WHERE id=?",
                        (p["ats"], p["slug"], p["region"], r["id"]))
        else:
            con.execute("UPDATE watchlist SET status='needs_run' WHERE id=?", (r["id"],))


def init(con=None) -> None:
    own = con is None
    con = con or connect()
    con.executescript(SCHEMA)
    _migrate(con)
    if not con.execute("SELECT 1 FROM answers").fetchone():
        ts = now()
        con.executemany(
            "INSERT INTO answers(category, question, answer, source, status, core, notes, updated_at)"
            " VALUES (?,?,'','questionnaire','needs_review',1,'',?)", [(c, q, ts) for c, q in QUESTIONNAIRE])
        con.executemany(
            "INSERT INTO answers(category, question, answer, source, status, core, notes, updated_at)"
            " VALUES ('Demographics',?,'Prefer not to say','you','approved',1,"
            "'Default for demographic questions; change it if you want a different answer given.',?)",
            [(q, ts) for q in DEMOGRAPHICS])
    con.commit()
    if own:
        con.close()
