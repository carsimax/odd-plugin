"""Differential (regression probe): every event, plus unknown ones, against a grid of degenerate stdin payloads, on fresh sandboxes: identical exit code and stdout."""
import re

import pytest

from hooks.hookkit import Sandbox, needs_v9, run_py, run_v9, spawn_env

pytestmark = needs_v9

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "StopFailure", "Stop", "SubagentStart", "SubagentStop", "SessionEnd", "Nope", ""]
STDINS = ["", "null", "[]", "1", '"x"', "{}", '{"session_id":null,"tool_name":null}']


def _norm(sb: Sandbox, text: str) -> str:
    # SessionStart prints a random scratch path under the sandbox's temp dir.
    return re.sub(r"scratch[^\s\"\\]*", "<scratch>", sb.norm(text))


@pytest.mark.parametrize("stdin", STDINS)
@pytest.mark.parametrize("event", EVENTS)
def test_degenerate_stdin_matches_v9(tmp_path, event, stdin):
    outs = []
    for name, runner in (("v9", run_v9), ("py", run_py)):
        sb = Sandbox(tmp_path, name)
        r = runner(event, stdin, spawn_env(sb.data, sb.home), cwd=sb.work)
        outs.append((r.returncode, _norm(sb, r.stdout)))
    assert outs[0] == outs[1]
