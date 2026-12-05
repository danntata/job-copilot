# Review and submit: implementation plan

> For agentic workers: use superpowers:executing-plans. Steps use checkboxes.

**Goal:** the Review screen shows the employer's real form, pre-filled and editable; approved
applications are submitted by a hidden browser on the owner's click.

**Architecture:** `copilot/forms.py` (pure: find the posting from `apply_url`, read the form from
Greenhouse, Ashby or Lever data, normalise fields, match answers, signature, approval hash, what is
missing). Two MCP tools store the form on the job. The dashboard renders the form, saves edits to the
job and the answer bank, and refuses to approve an incomplete form. C2: `helper/submit.py` drives
Playwright Chromium on the owner's PC; the helper exposes `/submit` and `/prepare`.

**Tech stack:** Python 3.12, FastAPI, httpx, SQLite, vanilla JS; Playwright (host only, C2).

Spec: `docs/superpowers/specs/2026-12-05-review-and-submit-design.md`.

## Global constraints

- Only the owner's click submits. Never retry a submit, press submit twice, create accounts, type
  passwords, solve or get round a CAPTCHA, or hide automation.
- Form requests use only `boards-api.greenhouse.io`, `jobs.ashbyhq.com`, `jobs.lever.co`,
  `jobs.eu.lever.co`, with slugs and ids checked before use.
- Consent answers are never saved to the answer bank and never ticked by Claude.
- Attachments come only from the job's own folder.
- Tests run in the app image with pytest; nothing touches the network.

## Files

| File | Responsibility |
|---|---|
| `copilot/forms.py` (new) | Posting reference, form readers, field model, matching, signature, hash, problems |
| `copilot/db.py` | Job columns `form`, `approved_hash`, `submit_status`, `submit_note`, `submitted_at` |
| `copilot/mcp_server.py` | `get_application_form`, `save_application_form` |
| `copilot/web.py` | Form answer endpoint, approve rules, submit queue endpoints that call the helper |
| `copilot/static/app.js`, `app.css` | New Review layout and form fields |
| `helper/submit.py` (new, C2) | Playwright submitter and prepare |
| `helper/helper.py` (C2) | `/submit`, `/prepare`, status |
| `RUN.md`, `README.md` | Tailoring step; Playwright setup |
| `tests/test_forms.py`, `tests/test_review.py`, `tests/test_submit.py` (new) | Tests |
| `tests/fixtures/forms/` | Saved Greenhouse, Ashby and Lever samples, local test pages |

## Tasks

### C1.1 `forms.py` (tests first)
- `posting_ref(url, slug_hint="")` for each system's apply and posting URLs, including Greenhouse
  `?gh_jid=` on company sites (needs the slug hint).
- `read_form(client, ref)` for Greenhouse, Ashby, Lever, built from the saved samples; other
  systems raise `FormError("needs the browser")`.
- Field kinds: standard, custom, demographic, consent. Choice options kept as labels.
- `normalise_question`, `bank_match(field, bank)`, `valid_answer(field, answer)`.
- `signature(fields)`, `approval_hash(form, cv_file, cover_file)`, `problems(form)`.

### C1.2 Database, tools, approve rules (tests first)
- Columns and JSON field; `get_application_form(job_id)` stores the read form with bank matches
  filled; `save_application_form(job_id, fields)` validates answers against options.
- `POST /api/jobs/{id}/form` `{key, answer}` saves an answer, clears *check this*, updates the bank
  (not consent). Approving (status `ready`) is refused with the list of problems; stores
  `approved_hash`. Changing an answer on an approved job moves it back to `tailored`.

### C1.3 Review screen
- Two columns: posting left; CV, cover letter, application questions right. Field inputs by type.
- Buttons: Approve, Approve and submit (read forms), Prepare (others), Back to review, Not applying,
  and Submit all approved (n) at the top. Disabled with the reason while problems remain.

### C2.1 Submitter (tests first, local pages)
- `helper/submit.py`: open, compare signature, fill, attach, check, submit once, wait for
  confirmation, screenshot; Needs you on CAPTCHA, sign-in, unknown required field, missing option,
  validation error or no confirmation, then reopen visibly filled.
- Tests with Playwright against local HTML pages in `tests/fixtures/forms/pages/`.

### C2.2 Helper and dashboard wiring
- Helper `/submit {job_ids}` queue, `/prepare {job_id}`, `/submit/status`. Dashboard proxies and
  shows submit status per job.

### Final
- README: Playwright setup on the host. RUN.md: tailoring step calls the two form tools.
- Full tests; rebuild; try the Review screen on a real tailored job; commit.
