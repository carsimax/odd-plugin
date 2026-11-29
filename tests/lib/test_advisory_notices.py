"""Ported from v9 lib/advisory-notices.spec.ts (the lib half: the notice functions; hook wiring is Phase 4 T3)."""
import pytest

from odd_claude.lib.advisory_notices import COORDINATOR_WRITE_NOTICE, SUBAGENT_GIT_NOTICE, advisory_notice, notice_output
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions


@pytest.fixture
def o(tmp_path):
    return StateOptions(data_dir=str(tmp_path))


def edit(tool="Edit", **extra):
    return {"tool_name": tool, "tool_input": {"file_path": "/x"}, **extra}


def bash(command, **extra):
    return {"tool_name": "Bash", "tool_input": {"command": command}, **extra}


def test_main_thread_write_tools_with_coordinator_on_yield_the_delegation_notice(o):
    write_delegation_mode("full", o)
    for tool in ["Edit", "Write", "NotebookEdit"]:
        assert advisory_notice(edit(tool), o) == COORDINATOR_WRITE_NOTICE
    assert "Coordinator mode is ON" in COORDINATOR_WRITE_NOTICE and "odd-worker" in COORDINATOR_WRITE_NOTICE


def test_agent_type_alone_is_the_main_thread(o):
    write_delegation_mode("full", o)
    assert advisory_notice(edit("Edit", agent_type="odd-worker"), o) == COORDINATOR_WRITE_NOTICE


def test_silent_with_coordinator_off_subagent_other_tools_and_non_object_input(o):
    for extra in [{"agent_id": "a1"}, {"agent_id": "a1", "agent_type": "odd-worker"}]:
        assert advisory_notice(edit("Edit", **extra), o) is None
    for tool in ["Read", "Agent", "edit", ""]:
        assert advisory_notice(edit(tool), o) is None
    for bad in [None, 5, "x", []]:
        assert advisory_notice(bad, o) is None
    write_delegation_mode("organic", o)
    assert advisory_notice(edit(), o) is None


def test_subagent_git_owned_commands_yield_the_parent_owns_git_notice(o):
    for cmd in ["git commit -m x", "git push origin main", "git -C /r commit -am y", "gh pr create --fill", "gh pr merge 3", "git add . && git commit -m z"]:
        assert advisory_notice(bash(cmd, agent_id="a1", agent_type="odd-worker"), o) == SUBAGENT_GIT_NOTICE, cmd
    assert "parent owns git" in SUBAGENT_GIT_NOTICE


def test_subagent_notice_silent_for_main_thread_and_other_commands(o):
    for cmd in ["git commit -m x", "git push origin main", "gh pr merge 3"]:
        assert advisory_notice(bash(cmd), o) is None, cmd
    for cmd in ["git status", "git diff", "npm test", "gh pr view 3"]:
        assert advisory_notice(bash(cmd, agent_id="a1"), o) is None, cmd


def test_malformed_tool_input_fails_open(o):
    for ti in [None, 5, "x", [], {}, {"command": 5}]:
        assert advisory_notice({"tool_name": "Bash", "agent_id": "a1", "tool_input": ti}, o) is None


def test_notice_output_joins_notices_into_one_additional_context():
    assert notice_output() is None
    assert notice_output(None, None) is None
    assert notice_output("a", None, "b") == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "a\n\nb"}}
