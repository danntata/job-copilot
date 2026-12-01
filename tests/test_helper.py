"""The helper's run control, with a fake Claude and a fake dashboard."""

import importlib.util
import subprocess
import sys
import time
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("helper_mod", Path(__file__).parent.parent / "helper" / "helper.py")


@pytest.fixture
def h(tmp_path, monkeypatch):
    mod = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(mod)
    mod.LOGS = tmp_path
    mod.script = "import time; time.sleep(0.2); print('done')"
    mod.commands, mod.queued, mod.closed, mod.close_calls = [], 0, 0, []
    real = subprocess.Popen

    def popen(cmd, **kw):
        if cmd[0] != "claude":
            return real(cmd, **kw)
        mod.commands.append(cmd)
        return real([sys.executable, "-c", mod.script], **kw)

    def api(path, body=None):
        if path == "/runs/close":
            mod.close_calls.append(body)
            return {"closed": mod.closed}
        return {"queued": mod.queued}

    monkeypatch.setattr(mod, "claude_bin", lambda: "claude")
    monkeypatch.setattr(mod.subprocess, "Popen", popen)
    mod.api = api
    return mod


def finish(h, runs=1):
    for _ in range(200):
        if len(h.close_calls) >= runs and h.state["proc"].poll() is not None and h.state["last_finished"]:
            time.sleep(0.1)
            return
        time.sleep(0.05)
    raise AssertionError("run didn't finish")


def test_tailor_run_uses_tailor_prompt_and_no_search_tools(h):
    assert h.start_run("tailor")["ok"]
    finish(h)
    assert "get_tailor_context" in h.commands[0][2]
    assert "mcp__claude_ai_apify" not in h.commands[0]
    assert h.state["error"] is None


def test_unknown_kind_refused(h):
    assert not h.start_run("anything; else")["ok"]
    assert h.commands == []


def test_tailor_waits_for_current_run_then_starts(h):
    h.queued = 1
    h.start_run("manual")
    assert h.start_run("tailor") == {"ok": True, "waiting": True}
    finish(h, runs=2)
    assert len(h.commands) == 2 and "get_tailor_context" in h.commands[1][2]


def test_nothing_queued_means_no_second_run(h):
    h.start_run("manual")
    h.start_run("tailor")
    finish(h)
    time.sleep(0.4)
    assert len(h.commands) == 1


def test_second_full_run_refused(h):
    h.start_run("manual")
    assert not h.start_run("manual")["ok"]
    finish(h)


@pytest.mark.parametrize("code", [0, 1])
def test_usage_limit_is_reported_and_not_retried(h, code):
    h.queued = 1
    h.script = f"import time,sys; time.sleep(0.3); print(\"You've hit your 5-hour limit, resets 3:40pm\"); sys.exit({code})"
    h.start_run("tailor")
    h.start_run("tailor")
    finish(h)
    time.sleep(0.5)
    assert "hit your 5-hour limit" in h.state["error"]
    assert len(h.commands) == 1


def test_run_left_open_is_closed_and_reported(h):
    h.closed = 1
    h.start_run("manual")
    finish(h)
    assert h.close_calls[0]["since"] and h.state["error"]


def test_stop_is_not_an_error_and_not_retried(h):
    h.queued, h.script = 1, "import time; time.sleep(30)"
    h.start_run("tailor")
    h.start_run("tailor")
    assert h.stop_run()["ok"]
    finish(h)
    time.sleep(0.3)
    assert h.state["error"] is None and len(h.commands) == 1
    assert h.close_calls[0]["reason"] == "Stopped by you."
