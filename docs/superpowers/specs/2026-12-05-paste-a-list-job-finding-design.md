# Paste-a-list job finding

Date: 2026-12-05. Status: approved design, not built.

## Goal

The owner finds companies in reels, articles and posts. They paste the list into Job Copilot, and
Job Copilot finds each company's job board and the relevant jobs on it, in Qatar or anywhere, with no
setup per company. Nothing is fixed in code: a new list works the same way.

This is part 1 of 2. Part 2 (a review-and-submit screen for applications) gets its own spec.

## Who does what

| Board | Read by | When |
|---|---|---|
| Ashby, Greenhouse, Lever, Workable, SmartRecruiters | The app, from their public job APIs | Straight after confirming, on "Check now", and at the start of every run |
| Anything else (Oracle, SuccessFactors, Workday, Avature, own sites) | Claude during a run, with API Anything, falling back to Firecrawl | Next run |

The app gets no new runtime dependency: it calls the five public APIs with `httpx`, which it
already has. API Anything is a tool for Claude on the host, not part of the app.

## 1. Paste box

On the Watchlist page, an **Add companies** box takes one company per line: a name (`Supabase`) or a
web address (`jobs.ashbyhq.com/supabase`, `careers.qatarairways.com`).

- Blank lines and surrounding spaces are ignored; at most 200 lines per paste.
- A line matching an existing entry (same company name ignoring case, or same board) is skipped.
- Each new line becomes a watchlist row with `status = 'new'`.
- The answer lists: added, already there, and how many were recognised as a known board.

The same action is available to Claude as an MCP tool, `add_watchlist_companies(lines)`, so a list
found during a session (for example from a video) goes in the same way.

## 2. Finding the board

Runs right after the paste, in the background, one row at a time.

**From an address.** If the line is a board address, the system and slug are read from it:

| Host and path | ats | slug |
|---|---|---|
| `jobs.ashbyhq.com/<slug>` | ashby | slug |
| `job-boards.greenhouse.io/<slug>`, `boards.greenhouse.io/<slug>` | greenhouse | slug |
| `jobs.lever.co/<slug>`, `jobs.eu.lever.co/<slug>` | lever | slug (EU flag for the EU host) |
| `apply.workable.com/<slug>` | workable | slug |
| `jobs.smartrecruiters.com/<slug>`, `careers.smartrecruiters.com/<slug>` | smartrecruiters | slug |

The row is `confirmed`: the owner gave the board. Any other address is saved as `careers_url` and the
row becomes `needs_run`.

**From a name.** Candidate slugs are made from the name: lower case, with spaces removed, with spaces
as hyphens, and without a trailing company suffix (Inc, Ltd, LLC, WLL, Group). Each candidate is tried
on the five APIs, one request each, five-second timeout. The first board that answers with at least
one job wins.

A name match can be the wrong company with the same name. So the row becomes `found`, and the page
shows the board link and up to five of its job titles with a **Confirm** button and a **Not this
one** button. Confirm makes it `confirmed`; Not this one makes it `needs_run`. If nothing answers,
the row is `needs_run`.

## 3. Instant check

Reads every `confirmed` row on one of the five boards. Started by Confirm, by **Check now** (one row
or all), and by a new MCP tool `check_watchlist_boards()` that every run calls first, so Claude spends
no tokens on these boards.

For each posting it keeps those that:

- **match by title**: any keyword of an enabled search, or a built-in list of security terms
  (security, cyber, GRC, risk, compliance, audit, privacy, IAM, identity, SOC, detection, incident,
  DevSecOps, infrastructure, cloud, platform). Case-insensitive, whole words.
- **could suit the owner's location**: in Qatar in any work mode, or remote. A remote posting is
  dropped only when it is clearly limited to a country or region outside the Gulf and EMEA, such as
  "Remote, US" or "Remote - Canada". Unclear ones are kept; scoring decides eligibility.

Kept jobs go through the existing `db.add_job` with the full description, `source` = the ats name,
`country` and `work_mode`, so duplicates merge as they do today. They appear in Jobs as new and
unscored; the next run scores and tailors them.

Each check sets the row's `last_checked`, `last_found` (jobs kept this time) and `last_error`.

## 4. Runs

RUN.md gains a watchlist step. Claude:

1. Calls `check_watchlist_boards()`.
2. For each `needs_run` row: finds the careers page (Firecrawl search) if there is none, works out the
   system, reads it with API Anything (learning the page the first time), and falls back to Firecrawl.
3. Records how to read it with `update_watchlist` (ats, careers_url, a one-line note), adds jobs with
   `add_jobs`, and marks the row checked.

A company whose board turns out to be one of the five is switched to that ats and slug, so the app
checks it from then on.

## 5. API Anything setup

Installed for Claude Code on the host as an MCP server, pinned to one reviewed version, with
`API_ANYTHING_LOCAL_ONLY=1` so nothing is fetched from or sent to the shared catalog. LinkedIn
operations are not used. Learned site specs stay on the owner's machine. The app's README notes the
setup command; the app does not depend on it.

## Data

New watchlist columns (added by the existing migration step):

| Column | Meaning |
|---|---|
| `ats_slug` | Board slug on the ats |
| `ats_region` | `eu` for Lever's EU host, else empty |
| `status` | `new`, `found`, `confirmed`, `needs_run`, `error` |
| `candidate` | JSON of the name match shown for confirmation: board link and sample titles |
| `last_found` | Jobs kept by the last check |
| `last_error` | Last error, one line |

Existing rows keep working: a row with `ats` in the five and a careers URL that matches the table above
gets its slug filled in and becomes `confirmed`; every other existing row becomes `needs_run`, keeping
its careers URL, ats and notes.

## Safety

- The app only contacts the five APIs, at addresses it builds from a slug that must match
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`. A pasted address is parsed, never fetched, so the paste box
  can't be used to reach other sites or the local network.
- Requests go one at a time with a short pause, a five-second timeout and no retries in a loop.
- Only one check runs at a time; a second Check now while one runs is told it is already running.
- Posting text is stored as data and never treated as instructions.
- No personal data goes into the repository; watchlist rows live in the database.

## Errors

Each row shows its status and last error in one line ("board not found", "timed out", "API answered
429, try later"). A failed row doesn't stop the others. A board that stops answering keeps its
slug and shows the error; the owner can clear the slug to search again.

## Tests

With saved sample answers from each of the five APIs:

- reading pasted lines (blank lines, duplicates, the 200 limit);
- recognising board addresses, including the EU Lever host and unknown hosts;
- making slug candidates from names;
- the title filter and the location filter, including "Remote, US" and unclear locations;
- turning each API's posting into an `add_job` record with the full description;
- slug validation rejecting anything outside the pattern.

The HTTP calls are replaced by the saved answers in tests; nothing hits the network.

## Out of scope

- Submitting applications (part 2).
- LinkedIn through API Anything.
- Running API Anything inside the app.
