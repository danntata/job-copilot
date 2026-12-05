"""Submit an approved application in a hidden browser, or hand it to the owner.

Runs on the owner's computer (Playwright with ordinary Chromium, or the installed Chrome or Edge for the
visible window; nothing disguises the automation).
Started only by the owner pressing submit in the dashboard. For one application it:

  1. opens the form, fills every approved answer and attaches the CV and cover letter;
  2. reads every answer back, and checks there is no required question the owner didn't review,
     no sign-in page and no CAPTCHA challenge;
  3. presses the form's submit button once and waits for the confirmation.

If anything in 1-2 isn't right it doesn't press submit: it opens the form, filled in, in a visible
window and reports 'needs_you'. If after pressing submit a challenge or an error shows, the
application wasn't sent, so the same happens. If there is simply no confirmation, it opens the form
empty and says so: the application may have gone through, and it must not be sent twice.
It never retries, types a password, creates an account or solves a CAPTCHA.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from pathlib import Path

CONFIRM = re.compile(r"(thank(s| you)[^.\n]{0,40}(appl|interest|submitt)|application (has been |was )?(submitted|received|sent)|"
                     r"we('ve| have) received your application|successfully (submitted|applied))", re.I)
CONFIRM_URL = re.compile(r"(/thanks|/confirmation|/success|submitted|application_confirmation)", re.I)
SUBMIT_NAME = re.compile(r"^\s*(submit|send|apply)( (my |your )?(application|now))?\s*$", re.I)
SIGNIN = re.compile(r"(sign in|log in|login|create (an )?account)", re.I)


class NeedsYou(Exception):
    """Stop and hand the form to the owner. fill: whether it's safe to fill the visible copy."""

    def __init__(self, reason: str, fill: bool = True):
        super().__init__(reason)
        self.fill = fill


# ------------------------------------------------------------------ locating

def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


ALIASES = {"location": ["candidate-location"]}     # Greenhouse: the city search box


def _target(page, f: dict):
    key = f["key"]
    for alias in ALIASES.get(key, []):
        loc = page.locator(f'[id="{alias}"]')
        if loc.count():
            return loc
    for sel in (f'[id="{_q(key)}"]', f'[name="{_q(key)}"]'):
        loc = page.locator(sel)
        if loc.count():
            return loc
    box = page.locator(f'[data-field-path="{_q(key)}"]')    # Ashby wraps each question in one of these
    if box.count():
        loc = box.first.locator("input:not([type=hidden]), textarea, select")
        if loc.count():
            return loc
    label = (f.get("label") or "").strip()[:80]
    if label:
        loc = page.get_by_label(label, exact=False)
        if loc.count():
            return loc
    return None


def _near_text(loc) -> str:
    """Text shown around an element, e.g. the chosen value of a search box."""
    return loc.first.evaluate("e => { let n = e; for (let i = 0; i < 5 && n; i++) { n = n.parentElement;"
                              " if (n && n.innerText && n.innerText.trim()) return n.innerText; } return ''; }")


# ------------------------------------------------------------------- filling

def _combobox(page, loc, answer: str) -> None:
    el = loc.first
    el.click()
    el.fill("")
    el.type(answer.split(",")[0].strip(), delay=15)   # 'Doha, Qatar' -> search 'Doha'
    words = [w for w in re.split(r"[\s,]+", answer.lower()) if w]
    deadline = time.time() + 6
    while time.time() < deadline:
        page.wait_for_timeout(300)
        opts = page.get_by_role("option")
        texts = [opts.nth(i).inner_text().strip() for i in range(min(opts.count(), 50))]
        pick = next((i for i, t in enumerate(texts) if t.lower() == answer.lower()), None)
        if pick is None:
            pick = next((i for i, t in enumerate(texts) if all(w in t.lower() for w in words)), None)
        if pick is not None:
            opts.nth(pick).click()
            page.wait_for_timeout(200)
            return
    raise NeedsYou(f"Couldn't choose '{answer}' in a search box")


def _yes_no_button(box, answer: str):
    button = box.locator("xpath=ancestor::*[.//button][1]").get_by_role("button", name=answer, exact=True)
    if not button.count():
        raise NeedsYou(f"Couldn't find the '{answer}' button")
    return button.first


def fill_field(page, f: dict, files: dict) -> None:
    answer = f.get("answer")
    if answer in (None, "", []):
        return
    t = f["type"]
    loc = _target(page, f)
    if t == "file":
        path = files.get(answer)
        if not path or not Path(path).is_file():
            raise NeedsYou(f"The file for '{f['label']}' is missing")
        if loc is None or loc.first.evaluate("e => e.type") != "file":
            raise NeedsYou(f"Couldn't find where to attach '{f['label']}'")
        loc.first.set_input_files(str(path))
        if not loc.first.evaluate("e => e.files && e.files.length > 0"):
            raise NeedsYou(f"Couldn't attach '{f['label']}'")
        return
    if loc is None:
        raise NeedsYou(f"Couldn't find the question '{f['label']}' on the page")
    first = loc.first
    tag = first.evaluate("e => e.tagName")
    itype = (first.evaluate("e => (e.type || '').toLowerCase()") or "")
    role = first.get_attribute("role") or ""
    if t == "multiselect":
        for value in answer:
            box = page.locator(f'[name="{_q(f["key"])}"][value="{_q(value)}"]')
            if not box.count():
                raise NeedsYou(f"'{value}' isn't a choice for '{f['label']}' any more")
            box.first.check()
        return
    if itype in ("radio",) or (itype == "checkbox" and t in ("select",)):
        choice = page.locator(f'[name="{_q(f["key"])}"][value="{_q(str(answer))}"]')
        if not choice.count():
            raise NeedsYou(f"'{answer}' isn't a choice for '{f['label']}' any more")
        choice.first.check()
        return
    if itype == "checkbox" and not first.is_visible():   # Ashby: Yes / No buttons over a hidden box
        _yes_no_button(first, str(answer)).click()
        page.wait_for_timeout(150)
        return
    if itype == "checkbox":                       # yes/no or consent as one box
        (first.check if str(answer).lower() == "yes" else first.uncheck)()
        return
    if tag == "SELECT":
        try:
            first.select_option(label=str(answer))
        except Exception:
            raise NeedsYou(f"'{answer}' isn't a choice for '{f['label']}' any more") from None
        return
    if role == "combobox" or t in ("select", "yesno"):
        _combobox(page, loc, str(answer))
        return
    first.fill(str(answer))


def check_field(page, f: dict) -> bool:
    """Read the answer back from the page."""
    answer = f.get("answer")
    if answer in (None, "", []) or f["type"] == "file":
        return True
    loc = _target(page, f)
    if loc is None:
        return False
    first = loc.first
    itype = (first.evaluate("e => (e.type || '').toLowerCase()") or "")
    if f["type"] == "multiselect":
        return all(page.locator(f'[name="{_q(f["key"])}"][value="{_q(v)}"]').first.is_checked() for v in answer)
    if itype == "radio" or (itype == "checkbox" and f["type"] == "select"):
        return page.locator(f'[name="{_q(f["key"])}"][value="{_q(str(answer))}"]').first.is_checked()
    if itype == "checkbox" and not first.is_visible():
        try:
            return _yes_no_button(first, str(answer)).get_attribute("aria-pressed") == "true"
        except NeedsYou:
            return False
    if itype == "checkbox":
        return first.is_checked() == (str(answer).lower() == "yes")
    if first.evaluate("e => e.tagName") == "SELECT":
        return first.evaluate("e => e.options[e.selectedIndex] ? e.options[e.selectedIndex].text.trim() : ''") == str(answer)
    value = first.input_value()
    if (first.get_attribute("role") or "") == "combobox" or f["type"] in ("select", "yesno"):
        near = _near_text(loc).lower()
        return value.strip() == str(answer) or all(w in near for w in re.split(r"[\s,]+", str(answer).lower()) if w)
    return value.strip() == str(answer).strip()


# -------------------------------------------------------------------- checks

UNREVIEWED_JS = """(keys) => {
  const known = new Set(keys);
  const seen = new Set(); const out = [];
  for (const e of document.querySelectorAll('input, textarea, select')) {
    if (!(e.required || e.getAttribute('aria-required') === 'true')) continue;
    if (e.type === 'hidden' || e.disabled) continue;
    const r = e.getBoundingClientRect(); if (!r.width && !r.height) continue;
    if (known.has(e.id) || known.has(e.name)) continue;
    const group = e.name || e.id; if (group && seen.has(group)) continue; seen.add(group);
    let filled = e.value && e.value.trim() !== '';
    if (e.type === 'radio' || e.type === 'checkbox') filled = !!document.querySelector(`[name="${CSS.escape(e.name)}"]:checked`);
    if (e.type === 'file') filled = e.files && e.files.length > 0;
    if (!e.id && !e.name) {       // the hidden twin of a search box: filled when the box above it is
      let n = e.parentElement; for (let i = 0; i < 4 && n; i++, n = n.parentElement) {
        const box = n.querySelector('[role=combobox][id]'); if (box) { if (known.has(box.id)) filled = true; break; } }
    }
    if (filled) continue;
    const label = (e.labels && e.labels[0] ? e.labels[0].innerText : e.getAttribute('aria-label') || e.placeholder || e.name || e.id || 'a question');
    out.push(label.replace(/\\s+/g, ' ').replace(/[*✱]/g, '').trim());
  }
  return out;
}"""


def unreviewed_required(page, fields: list[dict], extra: list[str] = ()) -> list[str]:
    keys = [f["key"] for f in fields if f.get("answer") not in (None, "", [])] + list(extra)
    return page.evaluate(UNREVIEWED_JS, keys)


def challenge_showing(page) -> bool:
    for sel in ('iframe[src*="hcaptcha"]', 'iframe[src*="recaptcha"][src*="bframe"]', 'iframe[title*="challenge" i]'):
        for i in range(page.locator(sel).count()):
            el = page.locator(sel).nth(i)
            box = el.bounding_box() if el.is_visible() else None
            if box and box["height"] >= 60 and box["width"] >= 60:
                return True
    return False


def signin_page(page) -> bool:
    return page.locator('input[type="password"]').count() > 0


def errors_showing(page) -> str:
    msgs = page.evaluate("""() => [...document.querySelectorAll('[role=alert], .error, .field-error, [aria-invalid=true]')]
        .filter(e => { const r = e.getBoundingClientRect(); return r.width || r.height; })
        .map(e => (e.innerText || e.getAttribute('aria-label') || e.name || 'a field').trim()).filter(Boolean).slice(0, 3)""")
    return "; ".join(msgs)


def submit_button(page):
    for loc in (page.locator('button[type="submit"]'), page.get_by_role("button", name=re.compile(r"submit", re.I)),
                page.locator('input[type="submit"]'), page.get_by_role("button", name=SUBMIT_NAME)):
        for i in range(loc.count()):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    raise NeedsYou("Couldn't find the form's submit button")


def confirmed(page) -> bool:
    try:
        body = page.inner_text("body", timeout=2000)
    except Exception:
        body = ""
    return bool(CONFIRM.search(body) or CONFIRM_URL.search(page.url))


# ---------------------------------------------------------------- one form

def _phone_country(page, fields: list[dict]) -> list[str]:
    """Greenhouse puts a country picker on the phone number. Use the country from the location answer."""
    box = page.locator('[id="country"][role="combobox"]')
    if not box.count():
        return []
    place = next((str(f.get("answer")) for f in fields if f["key"] == "location" and f.get("answer")), "")
    if not place:
        place = next((str(f.get("answer")) for f in fields if "country of residen" in f["label"].lower() and f.get("answer")), "")
    country = place.split(",")[-1].strip()
    if not country:
        raise NeedsYou("The phone number needs a country and there's no location answer to take it from")
    _combobox(page, box, country)
    return ["country"]


def fill_form(page, job: dict, files: dict) -> None:
    try:
        page.wait_for_selector("input:not([type=hidden]), textarea, select", timeout=20000)
    except Exception:
        raise NeedsYou("The form didn't appear") from None
    if signin_page(page) or (SIGNIN.search(page.title() or "") and not page.locator("form").count()):
        raise NeedsYou("The site asks you to sign in first")
    extra = []
    for f in job["fields"]:
        fill_field(page, f, files)
        extra += ALIASES.get(f["key"], []) if f.get("answer") not in (None, "", []) else []
    extra += _phone_country(page, job["fields"])
    for f in job["fields"]:
        if not check_field(page, f):
            raise NeedsYou(f"Couldn't confirm the answer to '{f['label']}'")
    missing = unreviewed_required(page, job["fields"], extra)
    if missing:
        raise NeedsYou("A required question wasn't in the form you reviewed: " + "; ".join(missing[:3]))
    if challenge_showing(page):
        raise NeedsYou("The form shows a CAPTCHA for you to complete")


def _window_note(error) -> str:
    return f" The browser window couldn't open ({error}): open the job's page yourself." if error else ""


def run(job: dict, files: dict, shots: Path | None = None, *, dry_run: bool = False, headless: bool = True,
        timeout_s: int = 30, handoff=None, launch=None, before_close=None) -> dict:
    """Submit one approved application. job: {id, apply_page, fields}. files: {'cv': path, 'cover_letter': path}.
    Returns {status: submitted | needs_you | failed | dry_run, note, screenshot}."""
    from playwright.sync_api import sync_playwright

    handoff = handoff or open_for_owner
    with sync_playwright() as pw:
        browser = (launch or pw.chromium.launch)(headless=headless)
        context = browser.new_context(locale="en-US")
        context.set_default_timeout(8000)
        page = context.new_page()
        pressed = False
        try:
            page.goto(job["apply_page"], wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            fill_form(page, job, files)
            if dry_run:
                return {"status": "dry_run", "note": "Filled and checked every answer; not submitted."}
            button = submit_button(page)
            pressed = True
            button.click()
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                page.wait_for_timeout(700)
                if confirmed(page):
                    shot = None
                    if shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        shot = shots / f"submitted-{datetime.now().strftime('%Y-%m-%d-%H%M')}.png"
                        page.screenshot(path=str(shot), full_page=True)
                    return {"status": "submitted", "note": "Submitted; the employer's confirmation was saved.",
                            "screenshot": str(shot) if shot else ""}
                if challenge_showing(page):
                    raise NeedsYou("A CAPTCHA appeared when submitting; the application wasn't sent")
                err = errors_showing(page)
                if err:
                    raise NeedsYou(f"The form showed an error, so it wasn't sent: {err[:160]}")
            raise NeedsYou("Pressed submit once but saw no confirmation. Check your email for one before "
                           "sending it again.", fill=False)
        except NeedsYou as e:
            note = str(e) + _window_note(handoff(job, files, str(e), e.fill))
            # Pressed and nothing came back: it may have been sent, so it must not be sent again blindly.
            return {"status": "needs_you" if e.fill else "unconfirmed", "note": note}
        except Exception as e:  # a broken page or browser: never press submit again
            note = f"Something went wrong{' after pressing submit; check your email' if pressed else ''}: {str(e)[:160]}"
            note += _window_note(handoff(job, files, note, not pressed))
            return {"status": "unconfirmed" if pressed else "needs_you", "note": note}
        finally:
            if before_close:
                before_close(page)
            context.close()
            browser.close()


# ------------------------------------------------------------- the owner's window

# The owner's window runs in the installed Chrome (or Edge) with its own Job Copilot profile, kept in the
# data folder. Sign-ins the owner makes there (a careers portal, LinkedIn) stay for next time. It is not the
# owner's everyday Chrome profile: Chrome won't let automation drive that one, and it's locked while Chrome
# is open. Playwright's own Chromium is the last resort (it fails to start on some PCs).
VISIBLE_CHANNELS = ("chrome", "msedge", None)
PROFILE_ROOT: Path | None = None       # set by the helper: <data>/copilot-data/browser-profile
_window = {"queue": None, "thread": None}
_window_lock = threading.Lock()


def launch_visible(pw, root: Path | None = None):
    """A visible browser context with a lasting profile (one folder per browser)."""
    root = root or PROFILE_ROOT or Path.home() / ".job-copilot-browser"
    error = None
    for channel in VISIBLE_CHANNELS:
        try:
            folder = root / (channel or "chromium")
            folder.mkdir(parents=True, exist_ok=True)
            return pw.chromium.launch_persistent_context(
                str(folder), headless=False, locale="en-US", no_viewport=True,
                **({"channel": channel} if channel else {}))
        except Exception as e:
            error = error or e
    raise error


def _open_tab(context, job: dict, files: dict, fill: bool) -> None:
    page = context.new_page()
    try:
        page.goto(job["apply_page"], wait_until="domcontentloaded", timeout=45000)
    except Exception:
        pass            # leave the tab open: the owner can still see or retry the page
    if fill:
        for f in job.get("fields") or []:
            try:
                fill_field(page, f, files)
            except Exception:
                pass    # the owner sees what's left
    page.bring_to_front()


def _retire(requests) -> None:
    with _window_lock:
        if _window["queue"] is requests:
            _window["queue"] = _window["thread"] = None


def _window_owner(requests) -> None:
    """Owns the window: opens each request as a tab, and ends when the owner closes the window."""
    import queue
    from playwright.sync_api import sync_playwright
    closed = threading.Event()
    try:
        with sync_playwright() as pw:
            context = None
            while True:
                try:
                    job, files, fill, reply = requests.get_nowait()
                except queue.Empty:
                    if context is None or closed.is_set() or not context.pages:
                        if context is not None:
                            break
                        job, files, fill, reply = requests.get()
                    else:
                        try:
                            context.pages[0].wait_for_timeout(400)   # let the browser's events run
                        except Exception:
                            pass
                        continue
                try:
                    if context is None:
                        context = launch_visible(pw)
                        context.on("close", lambda *_: closed.set())
                        blank = list(context.pages)
                    _open_tab(context, job, files, fill)
                    for p in blank:
                        p.close()      # the empty first tab a new window opens with
                    blank = []
                    reply["ok"] = True
                except Exception as e:
                    reply["error"] = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
                    if context is None:
                        _retire(requests)       # before answering, so the next request starts afresh
                        break
                finally:
                    reply["done"].set()
            if context is not None and not closed.is_set():
                try:
                    context.close()
                except Exception:
                    pass
    finally:
        _retire(requests)
        while not requests.empty():         # anything that arrived as the window closed: say so
            *_, reply = requests.get_nowait()
            reply.setdefault("error", "the browser window closed; try again")
            reply["done"].set()


def open_for_owner(job: dict, files: dict, reason: str, fill: bool = True) -> str:
    """Open the form (filled when it's safe) as a tab in the owner's window, left for them to finish.
    Returns '' once it's open, or why it couldn't open."""
    import queue
    reply = {"done": threading.Event()}
    with _window_lock:
        if _window["queue"] is None:
            _window["queue"] = queue.Queue()
            _window["thread"] = threading.Thread(target=_window_owner, args=(_window["queue"],), daemon=True)
            _window["thread"].start()
        _window["queue"].put((job, files, fill, reply))
    if not reply["done"].wait(60):
        return "the browser took too long to open the page"
    return "" if reply.get("ok") else (reply.get("error") or "the browser didn't start")
