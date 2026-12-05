# Review and submit

Date: 2026-12-05. Status: approved design, not built. Part 2 of 2 (part 1: paste-a-list job finding).

## Goal

The owner reviews each application inside Job Copilot, laid out as the employer's real form, with
the same questions and choices, pre-filled. They correct anything, approve, and press submit. The
app then submits exactly what was approved, in a hidden browser, and only asks for the owner when it
has to.

Nothing is submitted without the owner pressing **Approve and submit** or **Submit all approved**.

## Overview

| Stage | Where | What |
|---|---|---|
| Read the form | App (data) or helper (hidden browser) | When a job is tailored |
| Pre-fill | Claude during tailoring | Answers from the profile, files and answer bank; drafts marked *check this* |
| Review | Dashboard | The form as fields; edits save to the job and the answer bank |
| Submit | Helper on the owner's PC, Playwright, headless Chromium | One application at a time; a visible window only when stuck |

Build in two stages: **C1** reading the form and the new Review screen (useful alone: the owner can
still prefill and submit by hand), then **C2** the submitter.

## 1. Reading the form

Done when a job is tailored, through a new MCP tool `get_application_form(job_id)` that Claude calls
in the tailoring step. The result is stored on the job as `form`.

| System | How |
|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/<slug>/jobs/<id>?questions=true`: `questions`, `location_questions`, `demographic_questions`, `compliance` |
| Ashby | `jobs.ashbyhq.com/api/non-user-graphql`, operation `ApiJobPosting`: `applicationForm.sections[].fieldEntries` |
| Lever | The apply page's HTML (`jobs.lever.co/<slug>/<id>/apply`): standard fields and `cards[...]` custom questions |
| Workable, SmartRecruiters | The helper opens the apply page in the hidden browser and reads the rendered form |
| Anything else | Not read. The job gets **Prepare** instead of **Approve and submit** (see 4) |

The system and posting id come from the job's `apply_url` (parsed with `ats.parse_line` rules plus
the posting id). Requests use the same host allow-list and slug checks as part 1.

Each field is stored as:

```json
{"key": "<system field id>", "label": "Are you legally authorised to work in Qatar?",
 "type": "text | textarea | select | multiselect | radio | checkbox | yesno | file | date | number",
 "required": true, "options": ["Yes", "No"], "kind": "standard | custom | demographic | consent",
 "answer": "Yes", "source": "profile | file | bank:<id> | drafted", "check": false}
```

`form` also records `system`, `read_at` and `signature`: a hash of the keys, labels, types,
required flags and options, used to spot a changed form at submit time.

## 2. Pre-filling

In the tailoring step, after `get_application_form`:

- Standard fields (name, email, phone, location, LinkedIn, website) from the answer bank's profile
  answers; CV and cover letter from the tailored files.
- Other questions: matched to approved answer-bank entries by normalised question text (lower case,
  punctuation and filler words removed); for choice questions the answer must be one of the options.
- Demographic questions: the bank's default ("Prefer not to say" or the closest option).
- Consent questions (privacy notice, "I confirm this is accurate"): left unticked and marked
  *check this*; only the owner ticks them.
- Anything else: Claude drafts from the CV and answer bank, `source = drafted`, `check = true`, and
  saves the question with `save_answer(status='needs_review')` as today.

A new MCP tool `save_application_form(job_id, fields)` stores the filled form. `save_tailoring`
is unchanged.

## 3. The Review screen

- **Left:** the posting.
- **Right:** the tailored CV preview with **Re-tailor**, the cover letter, then **Application
  questions**: every field rendered as its type (text box, dropdown, radio, checkbox), required ones
  marked, *check this* shown on the ones to look at, CV and cover letter shown as attached files.
- Changing an answer saves it to the job and clears its *check this*. For custom questions it also
  saves to the answer bank as approved (`source = you`), updating the entry with the same normalised
  question or adding one; profile and demographic fields update their bank entries too. Consent
  ticks are never saved to the bank.
- Buttons per job: **Approve**, **Approve and submit** (forms that were read) or **Prepare** (others),
  **Back to review**, **Not applying**. At the top: **Submit all approved (n)**.
- **Approve** and **Approve and submit** stay disabled until every required field has an answer and
  nothing is marked *check this*; the button says what is missing.
- Approving stores `approved_hash`: a hash of every answer and both file names.

## 4. Submitting (C2)

The helper (`helper/helper.py`, on the owner's PC, listening on 127.0.0.1 only) gains a submit
queue. It uses Playwright with ordinary headless Chromium, a Job Copilot browser profile kept in the
data folder, and no stealth or fingerprint changes.

**Submit** (`POST /submit {job_ids}` from the dashboard): for each job, one at a time:

1. Load the job; skip with a reason if it isn't approved or its answers no longer match
   `approved_hash`.
2. Open `apply_url`. Read the live form and compare it with `form.signature`.
3. Fill every field with the approved answer; attach the CV and cover letter from the job folder.
4. Check: every required field filled, every answer accepted, no new required field.
5. Press the form's submit button once.
6. Wait up to 30 seconds for a confirmation (thank-you page or message, or the system's
   confirmation URL). Save a screenshot to the job folder.
7. Mark the job applied with `applied_at`, `submit_status = submitted` and an event
   "submitted by Job Copilot"; set a follow-up date as **I submitted it** does today.

**Needs you.** It stops before pressing submit, or after it if no confirmation appears, when it
meets: a CAPTCHA or bot check, a sign-in or account page, a required field that wasn't reviewed, an
option that no longer exists, a validation error, or no confirmation. It then opens the same page,
filled in, in a visible window, sets `submit_status = needs_you` with the reason, and moves on to
the next job. The owner finishes in that window, presses submit themselves, and clicks
**I submitted it**.

Expected: Lever forms carry an hCaptcha, so Lever jobs end in **Needs you** for one click.

**Prepare** (other sites): opens the apply page in a visible window and fills what it can match by
label from the approved answers; the owner does the rest and submits.

**Never:** retry a failed submit on its own, press submit twice, create an account, type a password,
solve or get round a CAPTCHA, or hide that the browser is automated.

## Data

New job columns: `form` (JSON), `approved_hash`, `submit_status` (`''`, `queued`, `submitting`,
`needs_you`, `submitted`, `failed`), `submit_note`, `submitted_at`. Answer-bank rows unchanged;
updates use the existing table.

## Errors and safety

- Only the owner's click starts a submit. The helper accepts requests from the dashboard only, as
  it does for runs.
- Files attached come only from the job's own folder.
- Each job shows its submit status and reason; a failure doesn't stop the queue.
- The helper never stores or types passwords. A sign-in page always means **Needs you**.
- The confirmation screenshot and events give a record of what was sent and when.

## Tests

- Form readers with saved samples from Greenhouse, Ashby and Lever; the hidden-browser reader against
  a local test page.
- Answer matching, choice validation, consent handling, bank updates on edit.
- The approve rules: disabled while a required field is empty or *check this* remains; a changed
  answer after approval blocks submit.
- The submitter against local test pages: a normal form submits and is marked applied; a CAPTCHA
  page, an unexpected required field, a sign-in page and a missing confirmation each end in
  **Needs you** without pressing submit twice.

## Out of scope

- LinkedIn Easy Apply.
- Signing in to portals for the owner, or creating accounts.
- Reading forms behind a sign-in (Oracle, SuccessFactors, Workday): **Prepare** only.
