"""Port of v9 hooks/lazy.spec.ts (6 `test(` calls): the lazy dispatcher (`run_hook_lazy`, the one the entry uses) against the eager one (`run_hook`)."""
import json
import os
from pathlib import Path

import pytest
from odd_claude.hooks.handlers import handlers as eager_handlers
from odd_claude.hooks.lazy import LAZY_HANDLERS, run_hook_lazy
from odd_claude.hooks.pre_tool_use import pre_tool_use
from odd_claude.hooks.run import RunResult, run_hook
from odd_claude.lib.state import StateOptions
from odd_claude.review.mode import ModeOptions, set_review_mode

from hooks.hookkit import REPO_ROOT, SAFE_ENV, git, log_lines
from hooks.stopkit import PKG0, PKG_DEP

HOOKS = REPO_ROOT / "payload" / "hooks" / "hooks.json"


def inputs_for(cwd):
    base = {"session_id": "s1", "cwd": str(cwd)}
    return [
        ("SessionStart", {**base, "source": "startup"}),
        ("UserPromptSubmit", {**base, "prompt": "hola, qué tal"}),
        ("UserPromptSubmit", {**base, "prompt": "/odd-status"}),
        ("PreToolUse", {**base, "tool_name": "Bash", "tool_input": {"command": "ls -la"}}),
        ("PreToolUse", {**base, "tool_name": "Bash", "tool_input": {"command": "git push origin main"}}),
        ("PreToolUse", {**base, "tool_name": "Read", "tool_input": {}}),
        ("PostToolUse", {**base, "tool_name": "Read", "tool_input": {"file_path": "/x"}}),
        ("Stop", {**base, "stop_hook_active": False}),
        ("Stop", {"session_id": "s1"}),
        ("StopFailure", {**base}),
        ("SubagentStart", {**base, "agent_id": "a1", "agent_type": "odd-worker"}),
        ("SubagentStop", {**base, "agent_id": "a1"}),
        ("SessionEnd", {**base}),
    ]


def opts(data):
    return StateOptions(data_dir=str(data), env=dict(SAFE_ENV))


def test_lazy_registry_registers_exactly_the_events_of_hooks_json_and_the_eager_twin_follows_it():
    raw = json.loads(HOOKS.read_text(encoding="utf-8"))
    assert sorted(LAZY_HANDLERS) == sorted(eager_handlers)
    assert sorted(LAZY_HANDLERS) == sorted(raw["hooks"])


@pytest.mark.parametrize("global_on", [False, True])
def test_run_hook_lazy_answers_byte_for_byte_like_run_hook(tmp_path, global_on):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    for n, (event, inp) in enumerate(inputs_for(cwd)):
        a, b = tmp_path / f"a{n}", tmp_path / f"b{n}"
        a.mkdir(), b.mkdir()
        if global_on:
            for d in (a, b):
                set_review_mode("enable", "global", str(cwd), ModeOptions(data_dir=str(d)))
        eager = run_hook(event, json.dumps(inp), opts(a))
        lazy = run_hook_lazy(event, json.dumps(inp), opts(b))
        assert RunResult(lazy.exit_code, lazy.stdout.replace(str(b), "<data>")) == RunResult(eager.exit_code, eager.stdout.replace(str(a), "<data>")), f"{event} {inp}"


def test_run_hook_lazy_fails_safe_unknown_event_empty_stdin_and_invalid_json_are_silent_with_exit_0(tmp_path):
    for event, stdin in (("Nope", "{}"), ("toString", "{}"), ("PreToolUse", ""), ("PreToolUse", "not json"), ("SessionStart", "{oops")):
        assert run_hook_lazy(event, stdin, opts(tmp_path)) == RunResult(0, ""), (event, stdin)


def test_run_hook_lazy_matches_the_eager_path_for_the_delivery_notice_and_a_real_stop_block(tmp_path):
    d = Path(os.path.realpath(tmp_path))
    repo = d / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "package.json").write_text(PKG0)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    origin = d / "origin.git"
    git(d, "clone", "-q", "--bare", str(repo), str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "fetch", "-q", "origin")
    git(repo, "remote", "set-head", "origin", "main")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "package.json").write_text(PKG_DEP)
    git(repo, "commit", "-q", "-am", "deps")
    a, b = d / "data-a", d / "data-b"
    for x in (a, b):
        set_review_mode("enable", "global", str(repo), ModeOptions(data_dir=str(x)))
    delivery = "gh pr create --fill"  # `git push` now also asks (S6b), which this notice-only comparison is not about
    cases = [
        ("PreToolUse", {"session_id": "s1", "cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": delivery}}, "unreviewed candidate"),
        ("Stop", {"session_id": "s1", "cwd": str(repo), "stop_hook_active": False}, "block"),
    ]
    import re

    for event, inp, word in cases:
        eager = run_hook(event, json.dumps(inp), opts(a))
        lazy = run_hook_lazy(event, json.dumps(inp), opts(b))
        assert word in eager.stdout, f"{event}: the eager path must show {word}: {eager.stdout}"
        assert not re.search(r"permissionDecision|deny", eager.stdout), event
        assert RunResult(lazy.exit_code, lazy.stdout.replace(str(b), "<data>")) == RunResult(eager.exit_code, eager.stdout.replace(str(a), "<data>")), event


@pytest.mark.parametrize("event", ["PreToolUse", "Stop"])
def test_run_hook_lazy_logs_the_same_handler_error_as_run_hook_for_a_non_object_stdin_with_rdd_off(tmp_path, event):
    for n, stdin in enumerate(("null", "5", '"x"', "[]")):
        a, b = tmp_path / f"a{n}", tmp_path / f"b{n}"
        a.mkdir(), b.mkdir()
        eager = run_hook(event, stdin, StateOptions(data_dir=str(a), env=dict(SAFE_ENV)))
        lazy = run_hook_lazy(event, stdin, StateOptions(data_dir=str(b), env=dict(SAFE_ENV)))
        assert lazy == eager, (event, stdin)
        assert [x.split(":")[0] for x in log_lines(b)] == [x.split(":")[0] for x in log_lines(a)], (event, stdin, "log")
        if stdin == "null" and event == "PreToolUse":
            assert len(log_lines(b)) == 1, "the handler error is logged"


def test_pre_tool_use_with_rdd_off_still_answers_the_advisory_notices_the_bash_delivery_notice_needs_rdd_on(tmp_path):
    raw = json.loads(HOOKS.read_text(encoding="utf-8"))
    assert [e.get("matcher") for e in raw["hooks"]["PreToolUse"]] == ["Bash|Edit|Write|NotebookEdit|Read|Grep|Glob|Agent|Task"]
    for tool_name in ("Read", "Agent", "mcp__x__y", "bash", ""):
        assert pre_tool_use({"session_id": "s1", "cwd": str(tmp_path / "project"), "tool_name": tool_name, "tool_input": {"command": " ".join(["git", "push", "origin", "main"])}}, StateOptions(data_dir=str(tmp_path))) is None, tool_name


def test_pre_tool_use_asks_the_gate_only_for_commands_that_can_be_a_delivery(tmp_path, monkeypatch):
    import odd_claude.review.gate as gate

    seen = []
    monkeypatch.setattr(gate, "delivery_notice", lambda i, o=None: seen.append(i["command"]))
    o = StateOptions(data_dir=str(tmp_path / "data"))
    for command in ("git status", "git push origin main", "gh pr create"):
        pre_tool_use({"session_id": "s1", "cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": command}}, o)
    assert seen == ["git push origin main", "gh pr create"]
