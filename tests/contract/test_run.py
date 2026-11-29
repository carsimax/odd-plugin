"""Black-box tests of the hook runner entry."""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from .impl import run


def tmp() -> str:
    return tempfile.mkdtemp(prefix="odd-run-")


def test_cli_session_start_records_state_and_emits_context():
    """CLI: SessionStart fixture records session start in state and emits context"""
    d = tmp()
    try:
        r = run("hook-runner", ["SessionStart"], input=json.dumps({"session_id": "sess-1", "hook_event_name": "SessionStart", "source": "startup"}), env={**os.environ, "CLAUDE_PLUGIN_DATA": d})
        assert r.returncode == 0
        out = json.loads(r.stdout)
        assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert re.search(r"Coordinator mode: OFF", out["hookSpecificOutput"]["additionalContext"])
        # the session state file: { version, data }
        state = json.loads(Path(d, "sessions", "sess-1.json").read_text())["data"]
        assert isinstance(state["startedAt"], str)
        assert state["source"] == "startup"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_cli_unknown_event_and_missing_data_dir_env_exit_0():
    """CLI: unknown event and missing data dir env exit 0 (the home default is used)"""
    home = tempfile.mkdtemp(prefix="odd-run-home-")
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_DATA")}
    env["ODD_CLAUDE_HOME"] = home
    try:
        a = run("hook-runner", ["Nope"], input="{}", env=env)
        assert a.returncode == 0
        assert a.stdout == ""
        b = run("hook-runner", ["SessionStart"], input='{"session_id":"x"}', env=env)
        assert b.returncode == 0
        assert re.search(r"Coordinator mode: OFF", json.loads(b.stdout)["hookSpecificOutput"]["additionalContext"])
        assert os.path.exists(os.path.join(home, "data")), "state went to ODD_CLAUDE_HOME/data"
    finally:
        shutil.rmtree(home, ignore_errors=True)
