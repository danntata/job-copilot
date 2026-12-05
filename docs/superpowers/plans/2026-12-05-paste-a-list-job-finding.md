# Paste-a-list job finding: implementation plan

> For agentic workers: use superpowers:executing-plans. Steps use checkboxes for tracking.

**Goal:** paste company names or board addresses into the Watchlist; the app finds each company's
board on five public job systems and adds matching jobs; runs handle the rest with API Anything.

**Architecture:** a pure module `copilot/ats.py` (address parsing, slug guesses, the five APIs,
posting to job, title and location filters) and an orchestration module `copilot/watch.py`
(database work: add companies, find boards, check boards, one-at-a-time lock). `web.py` and
`mcp_server.py` call `watch.py`. The Watchlist page gains a paste box and per-row status.

**Tech stack:** Python 3.12, FastAPI, httpx (already a dependency), SQLite, vanilla JS. Tests with
pytest and `httpx.MockTransport`; nothing touches the network.

Spec: `docs/superpowers/specs/2026-12-05-paste-a-list-job-finding-design.md`.

## Global constraints

- No new runtime dependency in the app.
- The app only contacts: `api.ashbyhq.com`, `boards-api.greenhouse.io`, `api.lever.co`,
  `api.eu.lever.co`, `apply.workable.com`, `api.smartrecruiters.com`. Never a pasted address.
- Slugs must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$` before any request.
- Five-second timeout, one request at a time, short pause between requests, no retry loops.
- At most 200 lines per paste. One check at a time across processes.
- Descriptions are stored whole. No personal data in the repository.
- Tests run in the app image: `docker run --rm -v <repo>:/src -w /src job-copilot:local sh -c "pip install -q pytest; python -m pytest -q"`.

## Files

| File | Responsibility |
|---|---|
| `copilot/ats.py` (new) | Pure functions and HTTP readers for the five systems |
| `copilot/watch.py` (new) | Watchlist actions on the database, background checks, lock |
| `copilot/db.py` | New watchlist columns; one-time status for existing rows |
| `copilot/web.py` | `/api/watchlist/bulk`, `/confirm`, `/reject`, `/check` |
| `copilot/mcp_server.py` | `add_watchlist_companies`, `check_watchlist_boards`; `update_watchlist` gains ats_slug and status |
| `copilot/static/app.js`, `app.css` | Paste box, status column, Confirm / Not this one / Check now |
| `RUN.md`, `README.md` | Watchlist step for runs; API Anything setup |
| `tests/test_ats.py`, `tests/test_watch.py` (new) | Tests |

## Interfaces

`copilot/ats.py`:

- `SYSTEMS = ("ashby", "greenhouse", "lever", "workable", "smartrecruiters")`
- `parse_line(line: str) -> dict` → `{"company", "ats", "slug", "region", "careers_url"}`; ats/slug empty when not a known board address; careers_url set for any address.
- `valid_slug(slug: str) -> bool`
- `slug_candidates(name: str) -> list[str]`
- `board_url(ats, slug, region="") -> str` (public page the owner can open)
- `fetch_postings(client: httpx.Client, ats, slug, region="") -> list[dict]` (raw postings; raises `BoardError`)
- `posting_detail(client, ats, slug, raw) -> dict` (SmartRecruiters only fetches details; others return raw)
- `to_job(ats, raw, company) -> dict` → `{"title", "company", "location", "country", "work_mode", "url", "apply_url", "posted_at", "description", "source"}`
- `title_matches(title, keywords: list[str]) -> bool`
- `location_fits(job: dict) -> bool`
- `class BoardError(Exception)` with a short human message.

`copilot/watch.py`:

- `add_companies(con, text_or_lines) -> dict` → `{"added": [...ids], "existing": [names], "known_board": n, "too_many": bool}`
- `find_board(con, watch_id, client=None) -> dict` (row)
- `confirm(con, watch_id) -> dict`, `reject(con, watch_id) -> dict`
- `check(con, watch_ids=None, client=None) -> dict` → `{"checked", "added", "merged", "errors", "busy"}`
- `start_in_background(fn, *args)` for web endpoints.

## Tasks

### Task 1: `ats.py` parsing, slugs and filters (tests first)

Tests in `tests/test_ats.py`:
- `parse_line` on each host form in the spec table, the EU Lever host, `careers.qatarairways.com`
  (careers_url, no ats, company "Qatarairways"), a bare name, surrounding spaces.
- `valid_slug` rejects `../x`, `a b`, `a/b`, empty, 101 characters.
- `slug_candidates("Arab Solutions WLL") == ["arabsolutions", "arab-solutions"]`;
  `slug_candidates("Supabase") == ["supabase"]`; parentheses dropped.
- `title_matches` whole words and phrases, case-insensitive; "Insecurity" does not match "security".
- `location_fits`: Doha onsite kept; Dubai onsite dropped; "Remote, AMER" dropped; "Remote - US"
  dropped; "Remote - Worldwide" kept; "EMEA Remote" kept; remote with no place kept.

### Task 2: `ats.py` readers and `to_job` (tests first)

Saved small sample answers for each system in the test file (shapes taken from the live APIs).
Tests: each `fetch_postings` via `httpx.MockTransport` returns the postings; 404 raises
`BoardError("board not found")`; a 429 raises `BoardError` mentioning 429; `to_job` gives the
full plain-text description (HTML unescaped and tags removed), url, country and work mode.

### Task 3: database columns and `watch.py` (tests first)

`db.MIGRATIONS["watchlist"]`: `ats_slug`, `ats_region`, `status`, `candidate`, `last_found`,
`last_error`. After adding, rows with empty status: a careers URL that `parse_line` reads as one of
the five → `confirmed` with slug; otherwise `needs_run`. Add `candidate` to `db.JSON_FIELDS`.

Tests in `tests/test_watch.py`: paste with blank lines and duplicates; 201 lines refused; a board
address is `confirmed`; a name found on a board is `found` with a candidate holding the link and up
to five titles; nothing found is `needs_run`; confirm and reject; `check` adds only matching jobs in
fitting places with full descriptions and records `last_found`; an error on one row doesn't stop the
next; a second check while locked returns `busy`; migration of an existing Ashby row.

### Task 4: web endpoints and MCP tools

`POST /api/watchlist/bulk {text}` (adds, then finds boards in the background),
`POST /api/watchlist/{id}/confirm` (confirms, then checks that row in the background),
`POST /api/watchlist/{id}/reject`, `POST /api/watchlist/check {ids?}` (background, 409 if busy).
MCP: `add_watchlist_companies(lines)`, `check_watchlist_boards(watch_ids=None)` (runs inline),
`update_watchlist` gains `ats_slug` and `status`. Tests call the functions directly.

### Task 5: Watchlist page

Paste box above the table; columns: On, Employer, Board (system + link or careers URL), Status
(with last check, jobs kept, error), actions (Confirm / Not this one for `found`, Check now for
`confirmed`, Remove). The page refreshes every few seconds while any row is `new` or a check runs.

### Task 6: RUN.md, README, API Anything

RUN.md watchlist step as in the spec. README: what the paste box does and the API Anything setup
command, pinned version, local-only. Register API Anything for Claude Code on the host.

### Task 7: verify

Full test suite in the app image; rebuild the container; paste a short list in the real page;
confirm the five reel companies check correctly; commit.
