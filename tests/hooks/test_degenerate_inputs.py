"""Every event, plus unknown ones, against a grid of degenerate stdin payloads, plus the PreToolUse notices and the stats coercion of hand-edited state."""
import pytest
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions

from hooks.hookkit import hook

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "StopFailure", "Stop", "SubagentStart", "SubagentStop", "SessionEnd", "Nope", ""]
STDINS = ["", "null", "[]", "1", '"x"', "{}", '{"session_id":null,"tool_name":null}']
SILENT_EVENTS = [e for e in EVENTS if e not in ("SessionStart", "SessionEnd")]


@pytest.mark.parametrize("stdin", STDINS)
@pytest.mark.parametrize("event", EVENTS)
def test_degenerate_stdin_exits_0_and_only_session_events_speak(tmp_path, event, stdin):
    r = hook(event, None, tmp_path, raw=stdin)
    assert r.exit_code == 0
    assert (r.stdout == "") == (event in SILENT_EVENTS or stdin == "null")  # a JSON `null` payload is ignored like any non-object
    if event == "SessionEnd" and stdin != "null":
        assert r.stdout == '{"terminalSequence":"\\u001b]0;\\u0007"}'


def pre(tmp_path, tool, command, **extra):
    return hook("PreToolUse", {"session_id": "s1", "tool_name": tool, "tool_input": {"command": command, "file_path": "/x"}, **extra}, tmp_path)


@pytest.mark.parametrize("mode", ["full", "organic"])
def test_a_writer_is_told_not_to_commit_and_nothing_else_speaks(tmp_path, mode):
    write_delegation_mode(mode, StateOptions(data_dir=str(tmp_path)))
    r = pre(tmp_path, "Bash", "git commit -m x", agent_id="a")
    assert r.exit_code == 0 and r.stdout.startswith('{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"Writers never commit, push or open or merge pull requests')
    for tool, command, extra in [("Write", "ls", {"agent_id": "a1"}), ("Bash", "git commit -m x", {}), ("Bash", "git push origin x", {}), ("Bash", "git   add .", {"agent_type": "odd-worker"}), ("Read", "git commit", {}), ("Bash", "echo git commit", {})]:
        r = pre(tmp_path, tool, command, **extra)
        assert (r.exit_code, r.stdout) == (0, ""), (tool, command, extra)


def test_the_coordinator_notice_speaks_on_an_edit_in_full_mode_only(tmp_path):
    write_delegation_mode("full", StateOptions(data_dir=str(tmp_path)))
    assert pre(tmp_path, "Edit", "ls").stdout.startswith('{"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":"Coordinator mode is ON: you delegate repository writes to a bounded odd-worke')
    organic = tmp_path / "o"
    write_delegation_mode("organic", StateOptions(data_dir=str(organic)))
    assert hook("PreToolUse", {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": "/x"}}, organic).stdout == ""
