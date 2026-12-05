"""Job Copilot helper: runs on your computer (not in Docker) so the dashboard can start Claude.

Listens on 127.0.0.1 only. The dashboard page calls it to:
  - start a background Claude Code run ("Run now") and stop it
  - run the optional twice-daily schedule
  - restore a backup (needs Docker on this computer)

Standard library only. Started and stopped by ./jc start / ./jc stop.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
sys.path.insert(0, str(REPO))
from copilot import backup as bk  # noqa: E402  (stdlib-only module)


def load_env() -> dict:
    env = {}
    f = REPO / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


ENV = load_env()
DATA = Path(ENV.get("JC_DATA_DIR") or REPO.parent).expanduser()
JC_PORT = int(ENV.get("JC_PORT", 3200))
PORT = int(ENV.get("HELPER_PORT", 3299))
LOGS = DATA / "copilot-data" / "logs"
ALLOWED_ORIGINS = {f"http://localhost:{JC_PORT}", f"http://127.0.0.1:{JC_PORT}"}

# Tools a background run may use without asking. Everything else (shell, file edits) is denied.
ALLOWED_TOOLS = ["ToolSearch", "mcp__job-copilot", "mcp__resume-matcher", "mcp__claude_ai_apify", "mcp__claude_ai_Firecrawl"]
PROMPT = ("Run the Job Copilot now (run kind: {kind}). Call get_run_context and follow its 'playbook' "
          "exactly, step by step, reporting progress as you go. Never submit applications. "
          "Finish with finish_run.")
TAILOR_TOOLS = ["ToolSearch", "mcp__job-copilot", "mcp__resume-matcher", "mcp__claude_ai_Firecrawl"]   # Firecrawl reads the full posting
TAILOR_PROMPT = ("Tailor the jobs queued in Job Copilot. Call get_tailor_context and follow its 'playbook' exactly, "
                 "reporting progress as you go. Don't search for or score jobs. Never submit applications. "
                 "Finish with finish_run.")
KINDS = ("manual", "scheduled", "tailor")
# What Claude prints when it can't work, so the dashboard can say why a run stopped.
PROBLEMS = [(r"hit your .{0,40}limit.*", None), (r"payment is past due", "Claude says a payment is past due. Check claude.ai/settings/billing."),
            (r"Not logged in|Please run /login", "Claude Code isn't signed in. Run: claude auth login")]

state = {"proc": None, "kind": None, "started": None, "log": None, "last_exit": None,
         "last_finished": None, "restore": None, "last_sched": None,
         "error": None, "stopped": False, "tailor_next": False}
lock = threading.Lock()


def claude_bin() -> str | None:
    home = Path.home()
    for c in (shutil.which("claude"), str(home / ".local/bin/claude"), str(home / ".local/bin/claude.exe"),
              "/usr/local/bin/claude", "/opt/homebrew/bin/claude"):
        if c and Path(c).exists():
            return c
    return None


def start_run(kind: str) -> dict:
    if kind not in KINDS:
        return {"ok": False, "error": "Unknown kind of run."}
    with lock:
        if state["proc"] and state["proc"].poll() is None:
            if kind == "tailor":
                state["tailor_next"] = True
                return {"ok": True, "waiting": True}
            return {"ok": False, "error": "A run is already in progress."}
        exe = claude_bin()
        if not exe:
            return {"ok": False, "error": "Claude Code isn't installed on this computer. See the README, step 4."}
        LOGS.mkdir(parents=True, exist_ok=True)
        log = LOGS / f"run-{datetime.now():%Y%m%d-%H%M%S}.log"
        prompt, tools = (TAILOR_PROMPT, TAILOR_TOOLS) if kind == "tailor" else (PROMPT.format(kind=kind), ALLOWED_TOOLS)
        cmd = [exe, "-p", prompt, "--allowedTools", *tools,
               "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit"]
        fh = log.open("w", encoding="utf-8")
        fh.write(f"$ claude -p ... (kind={kind}) started {datetime.now():%Y-%m-%d %H:%M}\n\n")
        fh.flush()
        # Own process group, so Stop ends Claude and everything it started.
        group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                 if WINDOWS else {"start_new_session": True})
        state.update(proc=subprocess.Popen(cmd, cwd=REPO, stdout=fh, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, **group),
                     kind=kind, started=datetime.now().isoformat(timespec="seconds"), log=str(log),
                     error=None, stopped=False, tailor_next=False)
        threading.Thread(target=_wait, args=(state["proc"], fh, utc_now()), daemon=True).start()
        return {"ok": True, "log": log.name}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def problem_in(text: str) -> str | None:
    for pattern, message in PROBLEMS:
        m = re.search(pattern, text, re.I)
        if m:
            return message or f"Claude stopped: {m.group(0).strip()}"
    return None


def api(path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{JC_PORT}/api{path}",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except Exception:
        return {}


def _wait(proc, fh, since: str) -> None:
    code = proc.wait()
    fh.close()
    log = tail(state["log"], 8)
    stopped = state["stopped"]
    found = problem_in(log)
    closed = api("/runs/close", {"since": since, "reason": "Stopped by you." if stopped else
                                 found or "Claude ended without closing the run."}).get("closed", 0)
    # A finished run may mention limits in its own summary, so its output only counts if it ended badly.
    bad = bool(code or closed or len(tail(state["log"]).splitlines()) < 6 and found)
    with lock:
        again = state["tailor_next"] and not stopped and not bad
        state.update(last_exit=code, last_finished=datetime.now().isoformat(timespec="seconds"), tailor_next=False,
                     error=(found or "Claude stopped before finishing (see the log in copilot-data/logs).")
                     if bad and not stopped else None)
    if again and api("/summary").get("queued"):
        start_run("tailor")


def stop_run() -> dict:
    with lock:
        p = state["proc"]
        if not p or p.poll() is not None:
            return {"ok": False, "error": "No run in progress."}
        state["stopped"] = True
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGTERM)
        return {"ok": True}


def tail(path: str | None, n: int = 25) -> str:
    if not path or not Path(path).exists():
        return ""
    return "\n".join(Path(path).read_text(encoding="utf-8", errors="replace").splitlines()[-n:])


def dashboard_settings() -> dict:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{JC_PORT}/api/settings", timeout=5) as r:
            return json.load(r)
    except Exception:
        return {}


def scheduler() -> None:
    while True:
        time.sleep(30)
        s = dashboard_settings()
        if not s.get("schedule_enabled"):
            continue
        hm = datetime.now().strftime("%H:%M")
        key = datetime.now().strftime("%Y-%m-%d ") + hm
        if hm in (s.get("run_times") or []) and state["last_sched"] != key:
            state["last_sched"] = key
            start_run("scheduled")


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=REPO, check=True, capture_output=True,
                   **({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}))


def do_restore(name: str) -> None:
    msgs = state["restore"]["messages"]
    try:
        z = DATA / "copilot-data" / "backups" / Path(name).name
        msgs.append("Stopping Job Copilot and Resume Matcher…")
        compose("stop")
        bk.restore(z, DATA, rm_volume=ENV.get("RM_VOLUME", "resume-data"), log=msgs.append)
        msgs.append("Starting again…")
        compose("up", "-d")
        msgs.append("Restore finished. Reload the page.")
        state["restore"]["done"] = True
    except Exception as e:  # noqa: BLE001
        msgs.append(f"Restore failed: {e}")
        state["restore"]["error"] = str(e)
        try:
            compose("up", "-d")
        except Exception:
            pass


# ------------------------------------------------------------- submitting
# The owner pressed submit in the dashboard, which checked and queued the jobs. One at a time, in a
# hidden browser (submit.py); anything that needs the owner opens in a visible window.

PLAYWRIGHT_HINT = ("Submitting needs Playwright on this computer. Run: python -m pip install --user playwright "
                   "then: python -m playwright install chromium, then restart Job Copilot.")
submits = {"queue": [], "busy": False}


def _submit_module():
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import submit
    submit.PROFILE_ROOT = DATA / "copilot-data" / "browser-profile"
    return submit


def _files(job: dict) -> dict:
    """The job's tailored files, only from inside its own folder."""
    root = (DATA / "applications").resolve()
    folder = (root / job.get("folder", "")).resolve()
    out = {}
    if not job.get("folder") or not folder.is_relative_to(root) or folder == root:
        return None
    for kind, name in (("cv", job.get("cv_file")), ("cover_letter", job.get("cover_file"))):
        if name:
            p = (folder / name).resolve()
            if p.is_relative_to(folder) and p.is_file():
                out[kind] = p
    return out, folder


def submit_worker() -> None:
    mod = _submit_module()
    while True:
        with lock:
            if not submits["queue"]:
                submits["busy"] = False
                return
            jid = submits["queue"].pop(0)
        job = api(f"/jobs/{jid}/submission")
        if not job or not job.get("approved"):
            api(f"/jobs/{jid}/submit-result", {"status": "failed", "note": "No longer approved; not submitted."})
            continue
        found = _files(job)
        files, folder = found if found else ({}, None)
        api(f"/jobs/{jid}/submit-result", {"status": "submitting"})
        try:
            r = mod.run(job, files, folder)
        except Exception as e:
            r = {"status": "failed", "note": f"The browser couldn't start: {str(e)[:160]}"}
        api(f"/jobs/{jid}/submit-result", {k: r.get(k, "") for k in ("status", "note", "screenshot")})


def start_submits(ids: list) -> dict:
    if _submit_module() is None:
        return {"ok": False, "error": PLAYWRIGHT_HINT}
    with lock:
        for i in ids:
            if int(i) not in submits["queue"]:
                submits["queue"].append(int(i))
        if submits["busy"]:
            return {"ok": True}
        submits["busy"] = True
    threading.Thread(target=submit_worker, daemon=True).start()
    return {"ok": True}


def prepare(jid: int) -> dict:
    mod = _submit_module()
    if mod is None:
        return {"ok": False, "error": PLAYWRIGHT_HINT}
    job = api(f"/jobs/{jid}/submission")
    if not job or not job.get("apply_page", "").startswith(("https://", "http://")):
        return {"ok": False, "error": "This job has no application page to open."}
    found = _files(job)
    error = mod.open_for_owner(job, found[0] if found else {}, "prepared for you", True)
    if error:
        note = f"The browser window couldn't open ({error}). Open the job's page yourself."
        api(f"/jobs/{jid}/submit-result", {"status": "failed", "note": note})
        return {"ok": False, "error": note}
    return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or origin in ALLOWED_ORIGINS

    def do_OPTIONS(self):  # noqa: N802
        self._send(204 if self._allowed() else 403, {})

    def do_GET(self):  # noqa: N802
        if not self._allowed():
            return self._send(403, {"error": "forbidden"})
        if self.path == "/status":
            p = state["proc"]
            running = bool(p and p.poll() is None)
            s = dashboard_settings()
            return self._send(200, {
                "running": running, "kind": state["kind"], "started": state["started"],
                "last_exit": state["last_exit"], "last_finished": state["last_finished"],
                "error": state["error"], "tailor_next": state["tailor_next"],
                "log_tail": tail(state["log"]), "claude_installed": bool(claude_bin()),
                "schedule": {"enabled": bool(s.get("schedule_enabled")), "times": s.get("run_times", [])},
                "restore": state["restore"]})
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if not self._allowed():
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        if self.path == "/run":
            return self._send(200, start_run(body.get("kind", "manual")))
        if self.path == "/stop":
            return self._send(200, stop_run())
        if self.path == "/submit":
            return self._send(200, start_submits(body.get("ids") or []))
        if self.path == "/prepare":
            return self._send(200, prepare(int(body.get("id") or 0)))
        if self.path == "/restore":
            if state["proc"] and state["proc"].poll() is None:
                return self._send(200, {"ok": False, "error": "Stop the run in progress first."})
            state["restore"] = {"name": body.get("name"), "messages": [], "done": False, "error": None}
            threading.Thread(target=do_restore, args=(body.get("name", ""),), daemon=True).start()
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})

    def log_message(self, *args):  # keep the terminal quiet
        pass


def main() -> None:
    threading.Thread(target=scheduler, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    # Runs left open by an earlier helper. Recent ones may belong to Claude in the desktop app.
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(microsecond=0).isoformat()
    api("/runs/close", {"before": old, "reason": "Closed: it never finished."})
    print(f"Job Copilot helper on http://127.0.0.1:{PORT} (data: {DATA})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
