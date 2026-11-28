"""Differential: the dispatcher (`python -m odd_claude.hooks.run`) against `node dist/hooks/run.js` for every event on degenerate stdin
(empty, invalid JSON, non-object JSON), an unknown event, and a data dir that is only the HOME default: exit code, stdout and data tree."""
import json
import os
from pathlib import Path

import pytest

from hooks.hookkit import Duo, log_lines, needs_v9, same_output

pytestmark = needs_v9

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "StopFailure", "Stop", "SubagentStart", "SubagentStop", "SessionEnd"]
STDINS = ["", "   ", "{oops", "null", "5", '"x"', "[]", "{}", "true", '{"session_id":"s1"}']


def _msg(line: str) -> str:
    """The message text is compared except for a JSON syntax error, whose wording belongs to V8 (`JSON.parse`) or to Python's `json` (limit: the line and its event are still compared)."""
    return line if "Cannot read properties" in line else line.split(":")[0]


@pytest.mark.parametrize("event", EVENTS)
def test_degenerate_stdin_matches_v9(tmp_path, event):
    d = Duo(tmp_path)
    for stdin in STDINS:
        d.run(event, stdin)
    d.same_tree(event)
    assert [_msg(d.v9.norm(x)) for x in log_lines(d.v9.data)] == [_msg(d.py.norm(x)) for x in log_lines(d.py.data)], "the hook log lines"


def test_unknown_events_are_silent_in_both(tmp_path):
    d = Duo(tmp_path)
    for event in ("Nope", "toString", "", "stop", "__proto__"):
        assert d.run(event, "{}") == (0, "")
    d.same_tree("unknown events write nothing")


def test_the_home_default_data_dir_matches_v9(tmp_path):
    same_output("SessionStart", json.dumps({"session_id": "x"}), tmp_path, env={"ODD_CLAUDE_DATA": None}, compare_tree=False)


def test_destructive_bash_input_is_silent_for_the_non_blocking_events(tmp_path):
    d = Duo(tmp_path)
    inp = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "rm -rf / && git reset --hard"}, "agent_id": "a1", "agent_type": "odd-claude:odd-worker"}
    for event in ("PreToolUse", "Stop", "SubagentStop", "PostToolUse"):
        d.run(event, inp)
    d.same_tree("destructive")


def test_non_ascii_and_escaped_payloads_round_trip_like_v9(tmp_path):
    d = Duo(tmp_path)
    d.run("UserPromptSubmit", json.dumps({"session_id": "s", "prompt": "emoji \U0001f600 and   sep and \u0007 bell"}, ensure_ascii=False))
    d.run("UserPromptSubmit", '{"session_id":"s","prompt":"lone \\ud800 surrogate"}')
    d.run("SessionEnd", json.dumps({"session_id": "s-é"}, ensure_ascii=False))
    d.same_tree("non-ascii")
