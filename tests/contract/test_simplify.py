"""Black-box tests: the setup CLI rejects the removed statusline flags, the hook runner still feeds stats."""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from .impl import run


def test_setup_rejects_statusline_on_as_unknown_argument():
    """setup rejects --statusline on as an unknown argument: exit 2, error on stderr, nothing on stdout"""
    r = run("setup", ["--statusline", "on"])
    assert r.returncode == 2
    assert re.search(r"unknown argument --statusline", r.stderr)
    assert r.stdout == ""


def test_setup_rejects_removed_statusline_flags_without_touching_settings():
    """setup rejects the removed statusline flags without touching settings (S3)"""
    d = tempfile.mkdtemp(prefix="odd-simplify-setup-")
    try:
        st = os.path.join(d, "settings.json")
        body = '{\n  "statusLine": {"type":"command","command":"x"}\n}\n'
        Path(st).write_text(body)
        for args in (["--statusline", "on", "--apply"], ["--replace-statusline"], ["--plugin-root", d]):
            r = run("setup", [*args, "--settings", st, "--data-dir", d])
            assert r.returncode == 2, " ".join(args)
            assert re.search(f"unknown argument {re.escape(args[0])}", r.stderr)
            assert Path(st).read_text() == body
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_subagent_start_stop_still_feed_stats_through_hook_runner():
    """SubagentStart/Stop still feed stats through the hook runner (S2, S4)"""
    d = tempfile.mkdtemp(prefix="odd-simplify-stats-")
    try:
        env = {**os.environ, "CLAUDE_PLUGIN_DATA": d}

        def hook(ev, i):
            return run("hook-runner", [ev], input=json.dumps({"hook_event_name": ev, "session_id": "s1", "agent_id": i, "agent_type": "odd-claude:odd-worker"}), env=env)

        assert hook("SubagentStart", "a1").returncode == 0
        assert hook("SubagentStart", "a2").returncode == 0
        assert hook("SubagentStop", "a1").returncode == 0
        r = run("stats", ["--session", "s1", "--data-dir", d])
        assert r.returncode == 0
        assert re.search(r"2 subagents \(1 running\)", r.stdout)
    finally:
        shutil.rmtree(d, ignore_errors=True)
