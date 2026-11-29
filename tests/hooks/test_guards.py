"""S6: the blocking PreToolUse guards through the hook entry. Output shape (Claude Code hooks reference, PreToolUse decision control):
`hookSpecificOutput.permissionDecision` deny|ask plus `permissionDecisionReason`. A subagent call carries `agent_id` in the hook input
(hooks reference, "Hooks in subagents": the input carries the agent_id and agent_type common fields)."""
import json

import pytest

from hooks.hookkit import hook

DENY = "odd-claude safety policy blocked a destructive shell command. Ask the user for an explicit safer plan."
CHILD = "odd-claude child safety blocked a recognized destructive command. Return an explicit safer plan to the parent; children cannot authorize data loss."


@pytest.fixture
def env(tmp_path):
    return {"ODD_CLAUDE_HOME": str(tmp_path / "odd"), "HOME": str(tmp_path)}


def call(tmp_path, env, tool, tool_input, **extra):
    r = hook("PreToolUse", {"session_id": "s", "cwd": str(tmp_path / "proj"), "tool_name": tool, "tool_input": tool_input, **extra}, tmp_path, env=env)
    assert r.exit_code == 0
    return json.loads(r.stdout) if r.stdout else None


def decision(tmp_path, env, tool, tool_input, **extra):
    out = call(tmp_path, env, tool, tool_input, **extra)
    return None if out is None else (out["hookSpecificOutput"].get("permissionDecision"), out["hookSpecificOutput"].get("permissionDecisionReason"))


def test_hard_deny_output_shape_and_verbatim_message(tmp_path, env):
    assert call(tmp_path, env, "Bash", {"command": "git push --force origin main"}) == {
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": DENY}
    }


@pytest.mark.parametrize("command", ["rm -rf /", "rm -rf ~", "rm -rf $HOME", "rm -rf ..", "git reset --hard", "git clean -fd", "git push -f", "git push --force-with-lease", "chmod -R 777 /", "chown -R root /x", "sh -c 'git reset --hard'", "find . -exec git reset --hard \;", "echo $(git reset --hard)", "eval 'rm -rf /'"])
def test_hard_denied_commands(tmp_path, env, command):
    assert decision(tmp_path, env, "Bash", {"command": command}) == ("deny", DENY)


def test_hard_deny_is_not_configurable_by_the_autonomous_env_or_files(tmp_path, env):
    proj = tmp_path / "proj" / ".odd-claude"
    proj.mkdir(parents=True)
    (proj / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}}))
    assert decision(tmp_path, {**env, "ODD_CLAUDE_AUTONOMOUS_MODE": "1"}, "Bash", {"command": "git push --force"}) == ("deny", DENY)


def test_data_arguments_are_exempt(tmp_path, env):
    assert call(tmp_path, env, "Bash", {"command": "grep -rn 'git reset --hard' docs"}) is None
    assert call(tmp_path, env, "Bash", {"command": "echo 'git push --force'"}) is None


def test_confirm_class_returns_ask_with_the_action_title(tmp_path, env):
    d, reason = decision(tmp_path, env, "Bash", {"command": "git push origin main"})
    assert d == "ask" and "Allow guarded git push?" in reason and "git push origin main" in reason
    assert decision(tmp_path, env, "Bash", {"command": "psql -c 'DROP TABLE users'"})[0] == "ask"
    assert decision(tmp_path, env, "Bash", {"command": "rm -r ./data"})[0] == "ask"
    assert decision(tmp_path, env, "Bash", {"command": "npm publish"})[0] == "ask"
    assert decision(tmp_path, env, "Bash", {"command": "git rebase main"})[0] == "ask"
    assert decision(tmp_path, env, "Bash", {"command": "git branch -D old"})[0] == "ask"


def test_autonomous_env_switch_allows_push_and_blocks_publish(tmp_path, env):
    on = {**env, "ODD_CLAUDE_AUTONOMOUS_MODE": "1"}
    assert call(tmp_path, on, "Bash", {"command": "git push origin main"}) is None
    assert decision(tmp_path, on, "Bash", {"command": "npm publish"}) == ("deny", DENY)
    assert decision(tmp_path, on, "Bash", {"command": "git rebase main"})[0] == "ask"
    assert decision(tmp_path, {**env, "ODD_CLAUDE_AUTONOMOUS_MODE": "true"}, "Bash", {"command": "git push origin main"})[0] == "ask"


def test_project_config_can_only_tighten_global_and_invalid_json_fails_safe(tmp_path, env):
    g = tmp_path / "odd"
    g.mkdir()
    (g / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}}))
    assert call(tmp_path, env, "Bash", {"command": "git push"}) is None
    p = tmp_path / "proj" / ".odd-claude"
    p.mkdir(parents=True)
    (p / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "block"}}))
    assert decision(tmp_path, env, "Bash", {"command": "git push"}) == ("deny", DENY)
    (p / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "confirm"}}))
    assert decision(tmp_path, env, "Bash", {"command": "git push"})[0] == "ask"
    (g / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "block"}}))
    (p / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}}))
    assert decision(tmp_path, env, "Bash", {"command": "git push"}) == ("deny", DENY)
    (p / "runtime-guardrails.json").write_text("{ nope")
    assert decision(tmp_path, env, "Bash", {"command": "git push"})[0] == "ask"
    (p / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": "true", "guardedCommands": {}}))
    assert decision(tmp_path, env, "Bash", {"command": "npm publish"})[0] == "deny"  # "true" is not the literal true, so the project turns autonomy off, but the global npmPublish block survives


@pytest.mark.parametrize(
    ("tool", "tool_input", "path"),
    [
        ("Read", {"file_path": "~/.ssh/id_rsa"}, "~/.ssh/id_rsa"),
        ("Write", {"file_path": "secrets/token.txt", "content": "x"}, "secrets/token.txt"),
        ("Edit", {"file_path": ".env.local", "old_string": "a", "new_string": "b"}, ".env.local"),
        ("Grep", {"pattern": "KEY", "path": ".env"}, ".env"),
        ("Glob", {"pattern": "*", "path": "~/.ssh"}, "~/.ssh"),
        ("Bash", {"command": "cat .env"}, ".env"),
    ],
)
def test_sensitive_paths_are_denied_with_the_verbatim_message(tmp_path, env, tool, tool_input, path):
    expected = f"odd-claude safety policy blocked access to sensitive path: {path}. Ask the user for an explicit safer plan."
    assert decision(tmp_path, env, tool, tool_input) == ("deny", expected)


def test_ordinary_tool_calls_pass_silently(tmp_path, env):
    assert call(tmp_path, env, "Read", {"file_path": "src/app.py"}) is None
    assert call(tmp_path, env, "Grep", {"pattern": "x"}) is None
    assert call(tmp_path, env, "Bash", {"command": "ls -la"}) is None


# ---- child safety: the hook input of a subagent call carries agent_id

def test_a_subagent_call_is_told_apart_by_agent_id_and_blocks_recognized_destructive_commands(tmp_path, env):
    sub = {"agent_id": "agent-abc123", "agent_type": "odd-worker"}
    for command in ["rm -r ./data", "psql -c 'DROP TABLE users'", "git restore .", "git branch -D old", "git rebase main", "find . -delete"]:
        assert decision(tmp_path, env, "Bash", {"command": command}, **sub) == ("deny", CHILD), command
        assert (decision(tmp_path, env, "Bash", {"command": command}) or (None, None))[1] != CHILD, command


def test_subagent_hard_deny_keeps_the_policy_message_and_ordinary_commands_pass(tmp_path, env):
    sub = {"agent_id": "agent-abc123", "agent_type": "odd-worker"}
    assert decision(tmp_path, env, "Bash", {"command": "git reset --hard"}, **sub) == ("deny", DENY)
    assert call(tmp_path, env, "Bash", {"command": "ls -la"}, **sub) is None


def test_agent_type_alone_is_not_a_subagent(tmp_path, env):
    assert decision(tmp_path, env, "Bash", {"command": "rm -r ./data"}, agent_type="main")[1] != CHILD


def test_subagent_confirm_class_still_asks(tmp_path, env):
    assert decision(tmp_path, env, "Bash", {"command": "npm publish"}, agent_id="a1")[0] == "ask"


def test_a_guard_failure_fails_open(tmp_path, env, monkeypatch):
    import odd_claude.lib.guards as g

    monkeypatch.setattr(g, "find_sensitive_tool_path", lambda *a: 1 / 0)
    assert call(tmp_path, env, "Bash", {"command": "git reset --hard"}) is None


def test_advisory_notices_are_kept_when_nothing_is_guarded(tmp_path, env):
    out = call(tmp_path, env, "Bash", {"command": "git commit -m x"}, agent_id="a1")
    assert "additionalContext" in out["hookSpecificOutput"] and "permissionDecision" not in out["hookSpecificOutput"]
