"""S4: a forced internal error inside the Python handler of each of the 9 events yields exit 0, an empty stdout and a `hooks.log` line.
The launcher patches one callee the handler uses (so the exception is raised inside the handler, in a real `run.main()` process)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hooks.hookkit import SRC

LAUNCHER = """
import importlib, sys
mod, attr = sys.argv[2], sys.argv[3]
m = importlib.import_module(mod)
def boom(*a, **k):
    raise RuntimeError("forced failure")
setattr(m, attr, boom)
sys.argv = ["run", sys.argv[1]]
from odd_claude.hooks import run
sys.exit(run.main())
"""

CASES = [
    ("SessionStart", "odd_claude.hooks.session_start", "build_session_context", {"session_id": "s1", "cwd": "/w/p", "source": "startup"}),
    ("UserPromptSubmit", "odd_claude.hooks.user_prompt_submit", "build_prompt_anchor", {"session_id": "s1", "prompt": "hola"}),
    ("PreToolUse", "odd_claude.lib.advisory_notices", "advisory_notice", {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": "ls"}}),
    ("PostToolUse", "odd_claude.hooks.post_tool_use", "read_delegation_mode", {"session_id": "s1", "tool_name": "Read", "tool_response": "x"}),
    ("StopFailure", "odd_claude.hooks.stop_failure", "classify_stop_failure", {"session_id": "s1", "error": "rate_limit"}),
    ("Stop", "odd_claude.lib.agent_status", "record_agent_status", {"session_id": "s1", "cwd": "/w/p", "stop_hook_active": False}),
    ("SubagentStart", "odd_claude.hooks.subagents", "record_subagent_start", {"session_id": "s1", "agent_id": "a1", "agent_type": "odd-worker"}),
    ("SubagentStop", "odd_claude.hooks.subagents", "record_subagent_stop", {"session_id": "s1", "agent_id": "a1"}),
    ("SessionEnd", "odd_claude.hooks.session_end", "record_agent_status", {"session_id": "s1", "reason": "other"}),
]


def spawn(tmp_path: Path, event: str, module: str, attr: str, payload: str, extra_env: dict | None = None):
    data = tmp_path / "data"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ODD_CLAUDE_DATA": str(data), "PYTHONPATH": str(SRC), "ODD_CLAUDE_NO_SKILL_REGISTRY": "1", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1", **(extra_env or {})}
    r = subprocess.run([sys.executable, "-c", LAUNCHER, event, module, attr], input=payload, capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60)
    return r, data


@pytest.mark.parametrize("event,module,attr,payload", CASES, ids=[c[0] for c in CASES])
def test_a_forced_exception_inside_the_handler_gives_exit_0_empty_stdout_and_a_hooks_log_line(tmp_path, event, module, attr, payload):
    r, data = spawn(tmp_path, event, module, attr, json.dumps(payload))
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    log = (data / "logs" / "hooks.log").read_text(encoding="utf-8")
    assert f"{event}: forced failure" in log, log


def test_a_failure_of_the_dispatcher_itself_is_silent_with_exit_0(tmp_path):
    r, _ = spawn(tmp_path, "SessionStart", "odd_claude.hooks.lazy", "run_hook_lazy", "{}")
    assert (r.returncode, r.stdout) == (0, "")


def test_an_unknown_event_and_non_utf8_stdin_are_silent_with_exit_0(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ODD_CLAUDE_DATA": str(tmp_path / "data"), "PYTHONPATH": str(SRC)}
    for event, stdin in (("Nope", b"{}"), ("SessionStart", b"\xff\xfe{"), ("SessionEnd", b"\x80")):
        r = subprocess.run([sys.executable, "-m", "odd_claude.hooks.run", event], input=stdin, capture_output=True, env=env, timeout=60)
        assert (r.returncode, r.stdout) == (0, b""), (event, r.stdout)
