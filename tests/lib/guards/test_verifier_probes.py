"""Regression probes from the independent T3 verifier: hard denies, confirms, non-guarded commands, env and config precedence, child safety,
sensitive path tools and malformed input."""
import json

import pytest
from odd_claude.lib.guards import CHILD_MESSAGE, DENY_MESSAGE, guard_decision
from odd_claude.lib.guards.bash_policy import AUTONOMOUS_ENV, Config, classify_guarded_command, load_runtime_guardrails_config

AUTONOMOUS_PUSH_ALLOWED = Config(True, {"gitPush": "allow"})


@pytest.mark.parametrize("command", [
    "rm -rf -- /", "rm -fr ~", 'bash -c "git reset --hard"', 'eval "rm -rf ."', "$(git clean -fdx)", "rm -rf /\n", "git reset --hard\n",
])
def test_hard_deny_even_with_push_allowed_under_autonomous_mode(command):
    assert classify_guarded_command(command, AUTONOMOUS_PUSH_ALLOWED) == "block"


@pytest.mark.parametrize("command", [
    "find . -exec rm -rf {} +", "psql -c 'DROP TABLE x'", "git push origin +main", "psql -c 'DELETE FROM x WHERE TRUE\n'",
])
def test_confirm(command):
    assert classify_guarded_command(command, Config()) == "confirm"


@pytest.mark.parametrize("command", ["psql -c 'DELETE FROM x WHERE id=1'", 'grep "rm -rf /" file', 'echo "git push --force"', "gh pr merge 1"])
def test_not_guarded(command):
    assert classify_guarded_command(command, Config()) == "not-guarded"


@pytest.mark.parametrize("value", ["true", " 1", "yes", "0"])
def test_env_value_other_than_exactly_1_is_not_autonomous(tmp_path, value):
    assert load_runtime_guardrails_config(None, {AUTONOMOUS_ENV: value, "ODD_CLAUDE_HOME": str(tmp_path)}).autonomous_mode is False


def test_project_empty_object_cancels_global_autonomous_mode(tmp_path):
    home, project = tmp_path / "home", tmp_path / "proj"
    (project / ".odd-claude").mkdir(parents=True)
    home.mkdir()
    (home / "runtime-guardrails.json").write_text(json.dumps({"autonomousMode": True}))
    env = {"ODD_CLAUDE_HOME": str(home)}
    assert load_runtime_guardrails_config(None, env).autonomous_mode is True
    (project / ".odd-claude" / "runtime-guardrails.json").write_text("{}")
    assert load_runtime_guardrails_config(str(project), env).autonomous_mode is False


def bash(command, **extra):
    return {"tool_name": "Bash", "tool_input": {"command": command}, **extra}


def test_child_with_agent_id_gets_the_child_message():
    assert guard_decision(bash("rm -r ./data", agent_id="a1"))["permissionDecisionReason"] == CHILD_MESSAGE


@pytest.mark.parametrize("extra", [{"agent_type": "odd-worker"}, {"agent_id": ""}])
def test_without_a_real_agent_id_the_destructive_command_asks(extra):
    assert guard_decision(bash("rm -r ./data", **extra))["permissionDecision"] == "ask"


def test_child_force_push_gets_the_general_deny_message():
    o = guard_decision(bash("git push --force", agent_id="a1"))
    assert (o["permissionDecision"], o["permissionDecisionReason"]) == ("deny", DENY_MESSAGE)


@pytest.mark.parametrize("tool,key,value", [
    ("Grep", "path", ".env"), ("Glob", "path", "config/secrets"), ("Edit", "file_path", "a/server.PEM"), ("NotebookEdit", "notebook_path", "auth.json"),
])
def test_sensitive_path_tools_are_denied(tool, key, value):
    assert guard_decision({"tool_name": tool, "tool_input": {key: value}})["permissionDecision"] == "deny"


@pytest.mark.parametrize("bad", [None, [], {"tool_name": "Bash", "tool_input": []}, {"tool_name": "Bash", "tool_input": {"command": 5}}])
def test_malformed_input_returns_none(bad):
    assert guard_decision(bad) is None
