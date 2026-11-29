"""Port of v9 hooks/lazy-load.spec.ts (2 `test(` calls): `python -m odd_claude.hooks.run <Event>` imports only the modules its event needs.
The probe runs the real entry (`run.main`) in a fresh interpreter and lists the `odd_claude.*` modules in `sys.modules` afterwards: cheap
events must not pull in the review engine (gate, risk, status, start, consent, ack) or another event's handler."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from odd_claude.review.mode import ModeOptions, set_review_mode

from hooks.hookkit import SRC

PROBE = """
import json, os, sys
sys.argv = ["run", sys.argv[1]]
from odd_claude.hooks import run
code = run.main()
with open(os.environ["ODD_PROBE_OUT"], "w") as f:
    json.dump(sorted(m for m in sys.modules if m.startswith("odd_claude.")), f)
sys.exit(code or 0)
"""

HANDLERS = [f"odd_claude.hooks.{n}" for n in ("post_tool_use", "pre_tool_use", "session_end", "session_start", "stop_failure", "stop", "subagents", "user_prompt_submit")]
ENGINE = [f"odd_claude.review.{n}" for n in ("gate", "risk", "status", "start", "consent", "ack")]


def loaded(tmp_path: Path, event: str, inp: dict, setup=None) -> tuple[list[str], str]:
    data = tmp_path / "data"
    data.mkdir()
    if setup:
        setup(data)
    out = tmp_path / "loaded.json"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ODD_CLAUDE_DATA": str(data), "PYTHONPATH": str(SRC), "ODD_PROBE_OUT": str(out), "ODD_CLAUDE_NO_SKILL_REGISTRY": "1", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}
    r = subprocess.run([sys.executable, "-c", PROBE, event], input=json.dumps(inp), capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(out.read_text()), r.stdout


def project(tmp_path: Path) -> dict:
    p = tmp_path / "project"
    p.mkdir()
    return {"session_id": "s1", "cwd": str(p)}


CASES = [
    ("PreToolUse non-delivery Bash, RDD off", "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}, "pre_tool_use", False),
    ("PreToolUse delivery, RDD off", "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}, "pre_tool_use", False),
    ("Stop, RDD off", "Stop", {"stop_hook_active": False}, "stop", False),
    ("PostToolUse", "PostToolUse", {"tool_name": "Read", "tool_input": {"file_path": "/x"}}, "post_tool_use", True),
    ("UserPromptSubmit", "UserPromptSubmit", {"prompt": "hola"}, "user_prompt_submit", True),
    ("SessionStart", "SessionStart", {"source": "startup"}, "session_start", True),
    ("SessionEnd", "SessionEnd", {}, "session_end", True),
    ("StopFailure", "StopFailure", {}, "stop_failure", True),
    ("SubagentStart", "SubagentStart", {}, "subagents", True),
]


@pytest.mark.parametrize("name,event,extra,own,review_free", CASES, ids=[c[0] for c in CASES])
def test_loads_neither_the_review_engine_nor_another_events_handler(tmp_path, name, event, extra, own, review_free):
    base = project(tmp_path)

    def off(data):  # explicit, so the case does not depend on the RDD default
        set_review_mode("disable", "global", base["cwd"], ModeOptions(data_dir=str(data)))

    files, _ = loaded(tmp_path, event, {**base, **extra}, off if "RDD off" in name else None)
    assert "odd_claude.hooks.run" in files, files
    for m in ENGINE:
        assert m not in files, f"{m} was loaded: {files}"
    for h in HANDLERS:
        if h != f"odd_claude.hooks.{own}":
            assert h not in files, f"{h} was loaded: {files}"
    if review_free:
        assert [f for f in files if f.startswith("odd_claude.review")] == [], files


def test_pre_tool_use_and_stop_load_the_delivery_notice_and_the_settle_engine_once_the_global_rdd_switch_is_on(tmp_path):
    base = project(tmp_path)

    def on(data):
        set_review_mode("enable", "global", base["cwd"], ModeOptions(data_dir=str(data)))

    pre, _ = loaded(tmp_path, "PreToolUse", {**base, "tool_name": "Bash", "tool_input": {"command": "git push origin main"}}, on)
    assert "odd_claude.review.gate" in pre, pre
    (tmp_path / "data").rename(tmp_path / "data-pre")
    (tmp_path / "loaded.json").unlink()
    stop, _ = loaded(tmp_path, "Stop", {**base, "stop_hook_active": False}, on)
    assert "odd_claude.hooks.stop" in stop, stop


def test_the_rdd_off_pre_tool_use_path_runs_the_guards_without_loading_the_review_engine(tmp_path):
    base = project(tmp_path)

    def off(data):
        set_review_mode("disable", "global", base["cwd"], ModeOptions(data_dir=str(data)))

    files, out = loaded(tmp_path, "PreToolUse", {**base, "tool_name": "Bash", "tool_input": {"command": "git push --force origin main"}}, off)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "odd_claude.lib.guards" in files and not [m for m in ENGINE if m in files], files
