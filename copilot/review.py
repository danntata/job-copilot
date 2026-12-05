"""The application form on a job: read it, pre-fill it, take the owner's edits, approve it.

Shared by Claude's connector (reading and pre-filling during tailoring) and the dashboard (the
owner's edits and approval). Consent questions are only ever answered by the owner.
"""

from __future__ import annotations

import httpx

from . import db, forms


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": "job-copilot (personal job search)"})


def _job(con, job_id: int) -> dict:
    j = db.get_job(con, job_id)
    if not j:
        raise ValueError(f"No job {job_id}")
    return j


def _slug_hint(con, job: dict) -> str:
    r = con.execute("SELECT ats_slug FROM watchlist WHERE ats='greenhouse' AND ats_slug!='' AND lower(company)=lower(?)",
                    (job["company"],)).fetchone()
    return r[0] if r else ""


def _bank(con) -> list[dict]:
    return db.rows(con.execute("SELECT id, question, answer, status FROM answers"))


def _to_fill(form: dict) -> list[str]:
    return [f"{f['key']}: {f['label']}" for f in form["fields"] if forms._empty(f.get("answer")) and f["kind"] != "consent"]


# -------------------------------------------------------------- reading

def fetch_form(con, job_id: int, client: httpx.Client | None = None) -> dict:
    """Read the job's application form and pre-fill what the app can. Stored on the job as 'form'."""
    job = _job(con, job_id)
    ref = None
    for link in (job.get("apply_url"), job.get("url")):
        ref = forms.posting_ref(link or "", _slug_hint(con, job))
        if ref:
            break
    if not ref:
        db.update_job(con, job_id, {"form": {"system": "", "apply_page": job.get("apply_url") or job.get("url") or "",
                                             "fields": [], "signature": "", "unsupported": True}})
        return {"read": False, "action": "prepare",
                "reason": "The apply link isn't on Greenhouse, Ashby, Lever, Workable or SmartRecruiters. "
                          "The owner gets Prepare: the form is filled in a visible window for them to finish."}
    if ref["system"] in forms.BROWSER_SYSTEMS:
        db.update_job(con, job_id, {"form": {"system": ref["system"], "apply_page": ref["apply_page"], "fields": [],
                                             "signature": "", "needs_browser": True}})
        return {"read": False, "action": "browser", "system": ref["system"],
                "reason": f"{ref['system']} forms are read by the helper's browser; leave it for now."}
    own = client is None
    client = client or _client()
    try:
        form = forms.read_form(client, ref)
    except forms.FormError as e:
        return {"read": False, "action": "prepare", "reason": str(e)}
    finally:
        if own:
            client.close()
    bank = _bank(con)
    for f in form["fields"]:
        if f["type"] == "file":
            label = f["label"].lower()
            if "cover" in label:
                f["answer"], f["source"] = ("cover_letter", "file") if job.get("cover_file") else ("", "")
            elif "resume" in label or "cv" in label.split() or f["key"] in ("resume", "_systemfield_resume"):
                f["answer"], f["source"] = "cv", "file"
            continue
        if f["kind"] == "consent":
            f["check"] = True
            continue
        hit = forms.bank_match(f, bank)
        if hit:
            f["answer"], f["source"] = hit[0], f"bank:{hit[1]}"
        elif f["kind"] == "demographic":
            default = forms.demographic_default(f)
            if default:
                f["answer"], f["source"] = default, "demographic"
    db.update_job(con, job_id, {"form": form, "approved_hash": ""})
    return {"read": True, "system": form["system"], "captcha": form["captcha"], "fields": form["fields"],
            "to_fill": _to_fill(form), "problems": forms.problems(form)}


def fill(con, job_id: int, answers: list[dict]) -> dict:
    """Claude's answers: [{key, answer, source?, check?}]. Drafted answers stay 'check this'."""
    job = _job(con, job_id)
    form = job.get("form") or {}
    by_key = {f["key"]: f for f in form.get("fields") or []}
    for a in answers:
        f = by_key.get(str(a.get("key")))
        if not f:
            raise ValueError(f"No field {a.get('key')!r} on this form")
        if f["kind"] == "consent":
            raise ValueError(f"'{f['label']}' is a consent question: only the owner answers it")
        value = forms.valid_answer(f, a.get("answer"))
        if value is None:
            choices = f" Choices: {', '.join(f['options'])}" if f.get("options") else ""
            raise ValueError(f"{a.get('answer')!r} isn't one of the answers '{f['label']}' takes.{choices}")
        source = a.get("source") or "drafted"
        f["answer"], f["source"] = value, source
        f["check"] = bool(a.get("check", source == "drafted"))
    db.update_job(con, job_id, {"form": form, "approved_hash": ""})
    return {"to_fill": _to_fill(form), "problems": forms.problems(form)}


# --------------------------------------------------------- the owner's side

def _save_to_bank(con, f: dict, value) -> None:
    if f["kind"] not in ("custom", "demographic") or f["type"] == "file":
        return
    text = ", ".join(value) if isinstance(value, list) else str(value)
    want = forms.normalise_question(f["label"])
    for row in _bank(con):
        if forms.normalise_question(row["question"]) == want:
            con.execute("UPDATE answers SET answer=?, status='approved', source='you', updated_at=? WHERE id=?",
                        (text, db.now(), row["id"]))
            con.commit()
            return
    con.execute("INSERT INTO answers(category, question, answer, source, status, notes, updated_at)"
                " VALUES (?, ?, ?, 'you', 'approved', 'From an application form', ?)",
                ("Demographics" if f["kind"] == "demographic" else "Application forms", f["label"], text, db.now()))
    con.commit()


def owner_answer(con, job_id: int, key: str, answer) -> dict:
    """The owner changed an answer: save it, clear 'check this', remember it for next time."""
    job = _job(con, job_id)
    form = job.get("form") or {}
    f = next((x for x in form.get("fields") or [] if x["key"] == key), None)
    if not f:
        raise ValueError("That question isn't on this form")
    if forms._empty(answer) or (f["kind"] == "consent" and str(answer).lower() == "no"):
        value = ""
    else:
        value = forms.valid_answer(f, answer)
        if value is None:
            raise ValueError(f"'{f['label']}' doesn't take that answer")
    f["answer"], f["source"], f["check"] = value, "you", False
    if value != "" and f["kind"] != "consent":
        _save_to_bank(con, f, value)
    fields = {"form": form, "approved_hash": ""}
    if job["status"] == "ready":
        fields["status"] = "tailored"
    return db.update_job(con, job_id, fields, event="approval withdrawn: answer changed" if job["status"] == "ready" else None)


def approve(con, job_id: int) -> dict:
    job = _job(con, job_id)
    form = job.get("form") or {}
    missing = forms.problems(form)
    if missing:
        raise ValueError("Not ready to approve: " + "; ".join(missing))
    return db.update_job(con, job_id, {"status": "ready", "approved_hash": forms.approval_hash(
        form, job.get("cv_file") or "", job.get("cover_file") or "")})


# ------------------------------------------------------------ before submitting

def recheck(con, job_id: int) -> tuple[bool, str]:
    """Read the live form again. If its questions changed, keep the answers that still fit and send
    the job back to review."""
    job = _job(con, job_id)
    form = job.get("form") or {}
    ref = forms.posting_ref(form.get("apply_page") or job.get("apply_url") or "", _slug_hint(con, job))
    if not ref:
        ref = forms.posting_ref(job.get("apply_url") or "", _slug_hint(con, job))
    if not ref or ref["system"] in forms.BROWSER_SYSTEMS:
        return True, ""
    try:
        with _client() as client:
            live = forms.read_form(client, ref)
    except forms.FormError as e:
        return False, str(e)
    if live["signature"] == form.get("signature"):
        return True, ""
    old = {f["key"]: f for f in form.get("fields") or []}
    for f in live["fields"]:
        prev = old.get(f["key"])
        if prev and not forms._empty(prev.get("answer")):
            value = forms.valid_answer(f, prev["answer"])
            if value is not None:
                f["answer"], f["source"], f["check"] = value, prev.get("source", ""), prev.get("check", False)
    db.update_job(con, job_id, {"form": live, "status": "tailored", "approved_hash": "", "submit_status": "",
                                "submit_note": "The employer changed the form; check the new questions."},
                  event="form changed before submitting")
    return False, "The employer changed the form since you approved it; it's back in review with the new questions."
