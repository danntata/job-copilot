"""Application forms: find the posting behind an apply link, read its questions, check answers.

Greenhouse and Ashby publish their forms as data and Lever's form is in its apply page's HTML, so
these three are read here. Workable and SmartRecruiters build their forms in the browser; the helper
reads those (FormError says so). Nothing here submits anything.

A field is a dict:
    key       the system's own field id (what the submitter fills)
    label     the question as the employer wrote it
    type      text | textarea | select | multiselect | yesno | checkbox | file | date | number
    required  bool
    options   choice labels, for select / multiselect
    kind      standard | custom | demographic | consent
    answer    str, list (multiselect) or, for files, 'cv' / 'cover_letter'
    source    profile | file | bank:<id> | demographic | drafted | you
    check     True until the owner has looked at it
"""

from __future__ import annotations

import hashlib
import html as htmllib
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import httpx

from .ats import TIMEOUT, valid_slug

BROWSER_SYSTEMS = ("workable", "smartrecruiters")


class FormError(Exception):
    """The form couldn't be read. The message is one short line for the owner."""


# ------------------------------------------------------------------ postings

def _gh_form(slug: str, pid: str) -> str:
    # The form on its own page: many companies show Greenhouse forms in a frame on their own site.
    return f"https://job-boards.greenhouse.io/embed/job_app?for={slug}&token={pid}"


def posting_ref(url: str, slug_hint: str = "") -> dict | None:
    """{system, slug, id, region, apply_page} for an apply or posting link on a known system."""
    if not url or not re.match(r"^https?://", url, re.I):
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    segs = [s for s in parts.path.split("/") if s]

    def ok(*vals):
        return all(valid_slug(v) for v in vals)

    if host == "jobs.ashbyhq.com" and len(segs) >= 2 and ok(segs[0], segs[1]):
        slug, pid = segs[0], segs[1]
        return {"system": "ashby", "slug": slug, "id": pid, "region": "",
                "apply_page": f"https://jobs.ashbyhq.com/{slug}/{pid}/application"}
    if host in ("job-boards.greenhouse.io", "boards.greenhouse.io") and len(segs) >= 3 and segs[1] == "jobs" \
            and ok(segs[0]) and segs[2].isdigit():
        slug, pid = segs[0], segs[2]
        return {"system": "greenhouse", "slug": slug, "id": pid, "region": "", "apply_page": _gh_form(slug, pid)}
    gh_jid = (parse_qs(parts.query).get("gh_jid") or [""])[0]
    if gh_jid.isdigit() and slug_hint and ok(slug_hint):
        return {"system": "greenhouse", "slug": slug_hint, "id": gh_jid, "region": "", "apply_page": _gh_form(slug_hint, gh_jid)}
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and len(segs) >= 2 and ok(segs[0], segs[1]):
        region = "eu" if host.startswith("jobs.eu.") else ""
        return {"system": "lever", "slug": segs[0], "id": segs[1], "region": region,
                "apply_page": f"https://{host}/{segs[0]}/{segs[1]}/apply"}
    if host == "apply.workable.com":
        if len(segs) >= 3 and segs[1] == "j" and ok(segs[0], segs[2]):
            slug, pid = segs[0], segs[2]
        elif len(segs) >= 2 and segs[0] == "j" and ok(segs[1]):
            slug, pid = "", segs[1]
        else:
            return None
        page = f"https://apply.workable.com/{slug + '/' if slug else ''}j/{pid}/apply/"
        return {"system": "workable", "slug": slug, "id": pid, "region": "", "apply_page": page}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and len(segs) >= 2 and ok(segs[0]):
        m = re.match(r"^(\d+)", segs[1])
        if m:
            return {"system": "smartrecruiters", "slug": segs[0], "id": m.group(1), "region": "",
                    "apply_page": f"https://jobs.smartrecruiters.com/{segs[0]}/{segs[1]}"}
    return None


# ---------------------------------------------------------------- field kinds

STANDARD = re.compile(r"^(first name|last name|full name|name|preferred first name|email|e-mail|phone|phone number|"
                      r"mobile|resume|cv|resume/cv|resume / cv|cover letter|linkedin.*|github.*|portfolio.*|"
                      r"website.*|current location|location|current company|twitter.*)$")
DEMOGRAPHIC = re.compile(r"\b(gender|race|ethnicity|ethnic|veteran|disability|disabled|sexual orientation|"
                         r"transgender|hispanic|latino)\b")
CONSENT = re.compile(r"\b(consent|i agree|agree to|i acknowledge|acknowledge|i certify|certify that|i confirm|"
                     r"confirm that|privacy (notice|policy)|terms (and|&) conditions|data processing)\b")


def _kind(label: str, options=()) -> str:
    l = re.sub(r"\s+", " ", (label or "").lower()).strip(" *✱:")
    if STANDARD.match(l):
        return "standard"
    if DEMOGRAPHIC.search(l):
        return "demographic"
    if CONSENT.search(l) or any(CONSENT.search((o or "").lower()) for o in options):
        return "consent"
    return "custom"


def _field(key, label, ftype, required, options=(), kind=None) -> dict:
    label = re.sub(r"\s+", " ", htmllib.unescape(label or "")).strip()
    options = [re.sub(r"\s+", " ", str(o)).strip() for o in options if str(o).strip()]
    return {"key": str(key), "label": label, "type": ftype, "required": bool(required), "options": options,
            "kind": kind or _kind(label, options), "answer": "", "source": "", "check": False}


# ------------------------------------------------------------------ readers

def _get(client: httpx.Client, method: str, url: str, **kw) -> httpx.Response:
    try:
        r = client.request(method, url, timeout=TIMEOUT * 2, follow_redirects=False, **kw)
    except httpx.TimeoutException:
        raise FormError("timed out reading the form") from None
    except httpx.HTTPError:
        raise FormError("couldn't reach the job board") from None
    if r.status_code == 404:
        raise FormError("posting not found; it may have closed")
    if r.status_code != 200:
        raise FormError(f"the job board answered {r.status_code}")
    return r


GH_TYPES = {"input_text": "text", "textarea": "textarea", "multi_value_single_select": "select",
            "multi_value_multi_select": "multiselect", "input_file": "file", "input_hidden": "hidden"}


def _greenhouse(client, ref) -> tuple[list[dict], bool]:
    data = _get(client, "GET", f"https://boards-api.greenhouse.io/v1/boards/{ref['slug']}/jobs/{ref['id']}?questions=true").json()
    out = []

    def add(q, kind=None):
        fields = q.get("fields") or []
        if fields:
            f = next((x for x in fields if x.get("type") == "input_file"), fields[0])
            ftype = GH_TYPES.get(f.get("type"), "text")
            if ftype == "hidden":
                return
            opts = [v.get("label") for v in f.get("values") or []]
            out.append(_field(f.get("name"), q.get("label"), ftype, q.get("required"), opts, kind))
        elif q.get("answer_options") is not None:      # demographic and compliance questions
            ftype = "multiselect" if q.get("type") == "multi_value_multi_select" else "select"
            out.append(_field(f"demographic_{q.get('id')}", q.get("label"), ftype, q.get("required"),
                              [o.get("label") for o in q.get("answer_options") or []], kind))

    for q in data.get("questions") or []:
        add(q)
    for q in data.get("location_questions") or []:
        add(q)
    demo = data.get("demographic_questions") or {}
    for q in (demo.get("questions") if isinstance(demo, dict) else demo) or []:
        add(q, "demographic")
    for block in data.get("compliance") or []:
        for q in block.get("questions") or []:
            add(q, "demographic")
    return out, False


ASHBY_QUERY = ("query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { "
               "jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) "
               "{ id title applicationForm { sections { title fieldEntries { ... on FormFieldEntry { id field isRequired } } } } } }")
ASHBY_TYPES = {"String": "text", "Email": "text", "Phone": "text", "LongText": "textarea", "Boolean": "yesno",
               "File": "file", "ValueSelect": "select", "MultiValueSelect": "multiselect", "Date": "date",
               "Number": "number", "Location": "text", "SocialLink": "text"}


def _ashby(client, ref) -> tuple[list[dict], bool]:
    body = {"operationName": "ApiJobPosting", "query": ASHBY_QUERY,
            "variables": {"organizationHostedJobsPageName": ref["slug"], "jobPostingId": ref["id"]}}
    data = _get(client, "POST", "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting", json=body).json()
    posting = (data.get("data") or {}).get("jobPosting")
    if not posting:
        raise FormError("posting not found; it may have closed")
    out = []
    for section in (posting.get("applicationForm") or {}).get("sections") or []:
        for e in section.get("fieldEntries") or []:
            f = e.get("field") or {}
            if not f or f.get("isDeactivated"):
                continue
            opts = [v.get("label") for v in f.get("selectableValues") or []]
            out.append(_field(f.get("path"), f.get("title"), ASHBY_TYPES.get(f.get("type"), "text"),
                              e.get("isRequired"), opts))
    return out, False


LEVER_TYPES = {"text": "text", "textarea": "textarea", "multiple-choice": "select", "dropdown": "select",
               "multiple-select": "multiselect", "file-upload": "file", "date": "date"}


def _lever(client, ref) -> tuple[list[dict], bool]:
    page = _get(client, "GET", ref["apply_page"]).text
    a = page.find('id="application-form"')
    form = page[a:] if a >= 0 else page
    out = []
    starts = [m.start() for m in re.finditer(r'<li class="application-question', form)] + [len(form)]
    for i in range(len(starts) - 1):
        chunk = form[starts[i]:starts[i + 1]]
        if "cards[" in chunk:
            continue
        m = re.search(r'class="application-label[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        label_html = m.group(1) if m else ""
        label = re.sub(r"<[^>]+>", " ", label_html).replace("✱", " ")
        inputs = re.findall(r'<(input|textarea|select)\b([^>]*)>', chunk)
        for tag, attrs in inputs:
            name = re.search(r'\bname="([^"]+)"', attrs)
            itype = (re.search(r'\btype="([^"]+)"', attrs) or [None, "text"])[1] if tag == "input" else tag
            if not name or itype in ("hidden", "submit"):
                continue
            name = name.group(1)
            if tag == "select":
                block = re.search(r'<select\b[^>]*name="' + re.escape(name) + r'".*?</select>', chunk, re.S)
                opts = [re.sub(r"<[^>]+>", "", o).strip() for o in re.findall(r"<option\b[^>]*>(.*?)</option>", block.group(0) if block else "", re.S)]
                opts = [o for o in opts if o and not o.lower().startswith("select")]
                out.append(_field(name, label, "select", "✱" in label_html, opts,
                                  "demographic" if name.startswith("eeo[") else None))
            else:
                ftype = {"file": "file", "textarea": "textarea", "checkbox": "checkbox"}.get(itype, "text")
                out.append(_field(name, label, ftype, "✱" in label_html or " required" in attrs))
            break
    for tag in re.findall(r'<input[^>]*cards\[[^\]]+\]\[baseTemplate\][^>]*>', form):
        card = re.search(r'name="cards\[([^\]]+)\]\[baseTemplate\]"', tag).group(1)
        value = re.search(r'value="([^"]*)"', tag)
        try:
            tpl = json.loads(htmllib.unescape(value.group(1))) if value else {}
        except ValueError:
            continue
        for n, f in enumerate(tpl.get("fields") or []):
            opts = [o.get("text") for o in f.get("options") or []]
            out.append(_field(f"cards[{card}][field{n}]", f.get("text"), LEVER_TYPES.get(f.get("type"), "text"),
                              f.get("required"), opts))
    return out, "h-captcha" in form or "g-recaptcha" in form


def signature(fields: list[dict]) -> str:
    """The form's shape: keys, labels, types, required flags and options. Answers don't count."""
    shape = sorted((f["key"], f["label"], f["type"], bool(f["required"]), list(f.get("options") or [])) for f in fields)
    return hashlib.sha256(json.dumps(shape, ensure_ascii=False).encode()).hexdigest()[:16]


def read_form(client: httpx.Client, ref: dict | None) -> dict:
    if not ref:
        raise FormError("the apply link isn't on a system the app can read")
    if ref["system"] in BROWSER_SYSTEMS:
        raise FormError(f"{ref['system']} forms are read in the browser")
    reader = {"greenhouse": _greenhouse, "ashby": _ashby, "lever": _lever}[ref["system"]]
    fields, captcha = reader(client, ref)
    if not fields:
        raise FormError("the form had no questions the app could read")
    return {"system": ref["system"], "apply_page": ref["apply_page"], "fields": fields, "captcha": captcha,
            "signature": signature(fields), "read_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}


# ------------------------------------------------------------------- answers

FILLER = {"please", "the", "a", "an", "your", "you", "do", "does", "are", "is", "to", "of", "and", "any", "have"}


def normalise_question(q: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).split()
    return " ".join(w for w in words if w not in FILLER)


def _option(options: list[str], answer: str) -> str | None:
    a = (answer or "").strip().lower()
    for o in options:
        if o.lower() == a:
            return o
    starts = [o for o in options if a.startswith(o.lower()) and not a[len(o):len(o) + 1].isalnum()]
    return max(starts, key=len) if starts else None


def valid_answer(field: dict, answer):
    """The answer in the form's own terms, or None if the form can't take it."""
    t = field.get("type")
    if t in ("select",):
        return _option(field.get("options") or [], str(answer or ""))
    if t == "multiselect":
        items = answer if isinstance(answer, list) else [x for x in re.split(r"[;,]\s*", str(answer or "")) if x]
        picked = [_option(field.get("options") or [], str(x)) for x in items]
        return picked if picked and all(picked) else None
    if t in ("yesno", "checkbox"):
        return _option(["Yes", "No"], str(answer or ""))
    if t == "file":
        return answer if answer in ("cv", "cover_letter") else None
    text = str(answer or "").strip()
    return text or None


def bank_match(field: dict, bank: list[dict]) -> tuple | None:
    """(answer, bank id) from an approved bank entry asking the same question, if the form accepts it."""
    want = normalise_question(field.get("label"))
    for row in bank:
        if row.get("status") != "approved" or normalise_question(row.get("question")) != want:
            continue
        ans = valid_answer(field, row.get("answer"))
        if ans is not None:
            return ans, row["id"]
    return None


DECLINE = re.compile(r"(decline|prefer not|don.?t wish|do not wish|not to (say|disclose|answer)|rather not)", re.I)


def demographic_default(field: dict) -> str | None:
    return next((o for o in field.get("options") or [] if DECLINE.search(o)), None)


def _empty(v) -> bool:
    return v is None or v == "" or v == []


def problems(form: dict | None) -> list[str]:
    """What stops approval: required fields without an answer, and answers still marked 'check this'."""
    out = []
    for f in (form or {}).get("fields") or []:
        if _empty(f.get("answer")):
            if f.get("required"):
                out.append(f"Answer: {f['label']}")
        elif f.get("check"):
            out.append(f"Check: {f['label']}")
    return out


def approval_hash(form: dict | None, cv_file: str, cover_file: str) -> str:
    answers = sorted((f["key"], f.get("answer")) for f in (form or {}).get("fields") or [])
    blob = json.dumps([answers, cv_file or "", cover_file or ""], ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
