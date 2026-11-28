"""Differential: PreToolUse (advisory notices, RDD delivery notice) against v9, with the global RDD switch off and on."""
import json
import os

import pytest
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions

from hooks.hookkit import Duo, git, needs_v9
from hooks.stopkit import PKG0, PKG_DEP, Fx

pytestmark = needs_v9

COMMANDS = ["ls", "git status", "git push", "git push origin feature", "gh pr create --fill", "gh pr merge 1", "gh pr view 1", "git pushx", "git commit -m x && git push", "git commit -m x", "git rebase main", "echo git push", "git -C x push", "cd a; git push", "git\tpush", "  git push  "]


def delivery(sb):
    f = Fx(sb.work, "none", data=sb.data)
    f.with_origin()
    git(f.repo, "checkout", "-q", "-b", "feature")
    (f.repo / "package.json").write_text(PKG_DEP)
    git(f.repo, "commit", "-q", "-am", "deps")
    return f


@pytest.mark.parametrize("on", [False, True])
def test_delivery_commands_match_v9(tmp_path, on):
    d = Duo(tmp_path, delivery)
    if on:
        for f in d.built:
            f.on()
    for c in COMMANDS:
        d.run("PreToolUse", lambda i, sb, c=c: {"session_id": "s1", "cwd": str(d.built[i].repo), "tool_name": "Bash", "tool_input": {"command": c}})
    for tool in ("Read", "Agent", "mcp__x__y", "bash", "", "Edit", "Write", "NotebookEdit"):
        d.run("PreToolUse", lambda i, sb, t=tool: {"session_id": "s1", "cwd": str(d.built[i].repo), "tool_name": t, "tool_input": {"command": "git push"}})
    d.same_tree("delivery")


@pytest.mark.parametrize("mode", ["full", "organic"])
def test_advisory_notices_match_v9(tmp_path, mode):
    d = Duo(tmp_path)
    d.each(lambda sb: write_delegation_mode(mode, StateOptions(data_dir=str(sb.data))))
    payloads = []
    for tool in ("Edit", "Write", "NotebookEdit", "Bash", "Read"):
        for extra in ({}, {"agent_id": "a1"}, {"agent_id": ""}, {"agent_id": 0}, {"agent_type": "odd-worker"}):
            for command in ("ls", "git commit -m x", "git push origin x", "gh pr create", "git   add .", "echo git commit"):
                payloads.append({"session_id": "s1", "tool_name": tool, "tool_input": {"command": command, "file_path": "/x"}, **extra})
    payloads += [{"session_id": "s1", "tool_name": "Bash", "agent_id": "a", "tool_input": "git commit"}, {"session_id": "s1", "tool_name": 5}, {"session_id": "s1", "tool_name": "Bash", "tool_input": None, "agent_id": "a"}]
    for p in payloads:
        d.run("PreToolUse", p)
    d.same_tree("advisory")
