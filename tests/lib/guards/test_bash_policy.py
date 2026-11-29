"""Port of tests/autonomous-guard.test.ts: classification, evaluation and runtime-guardrails config loading. Not ported (Pi-only): the YOLO and
super-YOLO waivers, the evaluateBashPolicies seam, the `piRemove` key and the per-push "always allow" variants. Names differ: the env switch is
ODD_CLAUDE_AUTONOMOUS_MODE and the config files are <oddHome>/runtime-guardrails.json and <project>/.odd-claude/runtime-guardrails.json."""
import json

import pytest
from odd_claude.lib.guards.bash_policy import (
    AUTONOMOUS_ENV,
    Config,
    classify_guarded_command,
    evaluate_guarded_command,
    guarded_command_preview,
    guarded_command_title,
    load_runtime_guardrails_config,
)

from .cases import CASES

OFF = Config(False, {})


def ids(v):
    return v[:50] if isinstance(v, str) else None


def no_pi(pairs):
    return [(c, e) for c, e in pairs if "pi remove" not in c]


@pytest.mark.parametrize("command", [*CASES["dataArgNotGuarded"], *CASES["vcsNotGuarded"]], ids=ids)
def test_guarded_words_inside_data_command_arguments_are_not_guarded_operations(command):
    assert classify_guarded_command(command, OFF) == "not-guarded"


@pytest.mark.parametrize(("command", "expected"), no_pi([*CASES["dataArgPairs"], *CASES["vcsPairs"]]), ids=lambda v: ids(v))
def test_opaque_forms_keep_the_lexical_guard(command, expected):
    assert classify_guarded_command(command, OFF) == expected


@pytest.mark.parametrize(
    "command",
    ["psql -c 'DROP TABLE users'", "mysql -e 'TRUNCATE TABLE users'", "sqlite3 app.db 'DELETE FROM users'", "git push origin main && rm -rf ./data", "sh -c \"psql -c 'DROP DATABASE app'\""],
)
def test_recognized_data_loss_requires_fresh_confirmation_even_in_autonomous_mode(command):
    assert classify_guarded_command(command, Config(True, {"gitPush": "allow"})) == "confirm"


def test_configured_blocks_outrank_data_loss_confirmation():
    assert classify_guarded_command("psql -c 'DROP TABLE users' && npm publish", Config(True, {"npmPublish": "block"})) == "block"


def test_quoted_separator_arguments_cannot_waive_hard_denial_or_invent_destruction():
    config = Config(True, {"gitPush": "allow"})
    for command in ["git push ';' -f main", "git push '|' --force main", "rm -r ';' /"]:
        assert classify_guarded_command(command, config) == "block", command
    for command in ['sh -c "psql -c \\"DROP TABLE users\\""', "psql -c 'DELETE FROM \"where\"'", "find cache -exec echo {} \; -exec rm -r {} \;", "sudo -n rm -r ./data", "command -p psql -c 'DROP TABLE users'"]:
        assert classify_guarded_command(command, config) == "confirm", command
    for command in ["echo ';' rm -r cache", "printf '%s ' ';' rm -r ./data"]:
        assert classify_guarded_command(command, config) == "not-guarded", command


def test_removal_after_reserved_words_in_backticks_and_in_eval_needs_fresh_confirmation():
    config = Config(True, {"gitPush": "allow"})
    for command in ["if true; then rm -rf data; fi", 'for d in a b; do rm -rf "$d"; done', "echo `rm -rf data`", "eval 'rm -rf data'"]:
        ev = evaluate_guarded_command(command, config)
        assert (ev.action, ev.data_loss) == ("confirm", True), command
    for command in ["if true; then rm -rf ~; fi", "echo `rm -rf /`", "eval 'rm -rf \"$HOME\"'"]:
        assert classify_guarded_command(command, config) == "block", command
    for command in ["if [ -f x ]; then echo ok; fi", 'for f in *; do cat "$f"; done', "echo `date`", 'eval "$(ssh-agent -s)"', 'grep "then rm -rf" x']:
        assert classify_guarded_command(command, config) == "not-guarded", command


@pytest.mark.parametrize(
    ("command", "config", "expected"),
    [
        ("git push origin main", OFF, "confirm"),
        ("git rebase main", OFF, "confirm"),
        ("npm publish", OFF, "confirm"),
        ("echo hello", OFF, "not-guarded"),
        ("git push --force origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git push --force-with-lease origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git push -f origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git reset --hard HEAD~1", Config(True, {}), "block"),
        ("rm -rf /", Config(True, {}), "block"),
        ("rm -rf ~", Config(True, {}), "block"),
        ("chmod -R 777 /etc", Config(True, {}), "block"),
        ("chown -R root /srv", Config(True, {}), "block"),
        ("git clean -fd", Config(True, {}), "block"),
        ("rm -rf $HOME", Config(True, {}), "block"),
        ("rm -rf $HOME/foo", Config(True, {}), "block"),
        ("git push origin feature/test", Config(True, {"gitPush": "allow"}), "allow"),
        ("git push", Config(True, {"gitPush": "allow"}), "allow"),
        ("git push feature/test && git status", Config(True, {"gitPush": "allow"}), "allow"),
        ("echo done || git push origin feature/test", Config(True, {"gitPush": "allow"}), "allow"),
        ("git push origin feature/test", Config(True, {"gitPush": "block"}), "block"),
        ("git push origin feature/test", Config(False, {"gitPush": "allow"}), "allow"),
        ("git rebase main", Config(True, {"gitRebase": "confirm"}), "confirm"),
        ("git branch -D old-feature", Config(True, {"gitBranchDeleteForce": "confirm"}), "confirm"),
        ("git branch -df old-feature", Config(True, {"gitBranchDeleteForce": "confirm"}), "confirm"),
        ("git branch --delete --force old-feature", Config(True, {"gitBranchDeleteForce": "confirm"}), "confirm"),
        ("git branch -D old-feature", Config(True, {"gitBranchDeleteForce": "allow"}), "allow"),
        ("npm publish", Config(True, {"npmPublish": "block"}), "block"),
        ("git -C /repo push --force origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git --work-tree=/tmp push --force origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git -C /repo push -f origin main", Config(True, {"gitPush": "allow"}), "block"),
        ("git -C /repo push origin feat", Config(True, {"gitPush": "allow"}), "allow"),
        ("git -C /repo push origin feat", OFF, "confirm"),
        ("git push origin main", Config(True, {}), "allow"),
        ("git rebase main", Config(True, {}), "confirm"),
        ("npm publish", Config(True, {}), "block"),
    ],
)
def test_classification_contract(command, config, expected):
    assert classify_guarded_command(command, config) == expected


def test_hard_denies_cannot_be_configured_away():
    for action in ("allow", "confirm", "block"):
        assert classify_guarded_command("git push --force origin main", Config(True, {"gitPush": action})) == "block"


def test_collects_guarded_matches_in_command_order_and_applies_full_command_precedence():
    command = "npm publish && git push origin main && git rebase main"
    ev = evaluate_guarded_command(command, Config(True, {"gitPush": "allow", "gitRebase": "confirm", "npmPublish": "block"}))
    assert [(m.key, m.action) for m in ev.matches] == [("npmPublish", "block"), ("gitPush", "allow"), ("gitRebase", "confirm")]
    assert [command[m.trigger_index :].split()[0] for m in ev.matches] == ["publish", "push", "rebase"]
    assert ev.action == "block"
    assert evaluate_guarded_command("git rebase main && git push --force origin main", Config(True, {"gitRebase": "allow", "gitPush": "allow"})).action == "block"


def test_git_dash_c_stores_the_push_token_offset():
    command = f"git -C /{'very-long-path/' * 30} push origin main"
    ev = evaluate_guarded_command(command, OFF)
    assert command[ev.trigger_index : ev.trigger_index + 4] == "push"
    assert "push origin main" in guarded_command_preview(command, ev.trigger_index)
    command = f"git -C /{'push-path/' * 30} push origin main"
    assert evaluate_guarded_command(command, OFF).trigger_index == command.rindex("push")


def test_repeated_forced_branch_deletions_remain_separate_matches():
    ev = evaluate_guarded_command("git branch --delete --force old && git branch --delete --force older", OFF)
    assert [m.key for m in ev.matches] == ["gitBranchDeleteForce", "gitBranchDeleteForce"]
    assert guarded_command_title(ev.key, ev.matches) == "Allow guarded actions: forced git branch deletion; forced git branch deletion?"


def test_titles_and_previews():
    assert guarded_command_title("gitPush") == "Allow guarded git push?"
    assert guarded_command_title("gitRebase") == "Allow guarded git rebase?"
    assert guarded_command_title("gitBranchDeleteForce") == "Allow guarded forced git branch deletion?"
    assert guarded_command_title("npmPublish") == "Allow guarded npm publish?"
    assert guarded_command_title(None) == "Allow guarded command?"
    command = "noise " * 80 + "npm publish --tag beta"
    preview = guarded_command_preview(command, command.index("npm publish"))
    assert "npm publish --tag beta" in preview and preview.startswith("…") and len(preview) <= 180


# ---- runtime guardrails config

def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")


@pytest.fixture
def homes(tmp_path):
    home, project = tmp_path / "odd", tmp_path / "project"
    return home, project, {"ODD_CLAUDE_HOME": str(home), "HOME": str(tmp_path)}, home / "runtime-guardrails.json", project / ".odd-claude" / "runtime-guardrails.json"


def test_config_is_off_when_no_file_exists(homes):
    _, project, env, _, _ = homes
    assert load_runtime_guardrails_config(str(project), env) == OFF


def test_env_switch_one_activates_autonomous_mode(homes):
    _, project, env, _, _ = homes
    assert load_runtime_guardrails_config(str(project), {**env, AUTONOMOUS_ENV: "1"}) == Config(True, {})


@pytest.mark.parametrize("value", ["0", "true", ""])
def test_env_switch_other_values_do_not_activate(homes, value):
    _, project, env, _, _ = homes
    assert load_runtime_guardrails_config(str(project), {**env, AUTONOMOUS_ENV: value}).autonomous_mode is False


def test_global_config_activates_autonomous_mode(homes):
    _, project, env, g, _ = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}})
    assert load_runtime_guardrails_config(str(project), env) == Config(True, {"gitPush": "allow"})


def test_project_config_can_only_tighten_the_global_config(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "allow", "npmPublish": "confirm"}})
    write(p, {"autonomousMode": True, "guardedCommands": {"gitPush": "confirm", "npmPublish": "allow"}})
    # every guarded key is resolved on the global side, so keys neither file names keep their default
    assert load_runtime_guardrails_config(str(project), env) == Config(
        True, {"gitPush": "confirm", "npmPublish": "confirm", "gitRebase": "confirm", "gitBranchDeleteForce": "confirm"}
    )
    write(p, {"autonomousMode": False, "guardedCommands": {"gitRebase": "allow"}})
    assert load_runtime_guardrails_config(str(project), env) == Config(
        False, {"gitPush": "allow", "npmPublish": "confirm", "gitRebase": "confirm", "gitBranchDeleteForce": "confirm"}
    )


@pytest.mark.parametrize(
    ("command", "key"), [("git push", "gitPush"), ("npm publish", "npmPublish"), ("git rebase main", "gitRebase"), ("git branch -D x", "gitBranchDeleteForce")]
)
def test_project_config_alone_cannot_relax_the_guards(homes, command, key):
    _, project, env, _, p = homes
    write(p, {"autonomousMode": True, "guardedCommands": {"gitPush": "allow", "npmPublish": "allow", "gitRebase": "allow", "gitBranchDeleteForce": "allow"}})
    config = load_runtime_guardrails_config(str(project), env)
    assert config.autonomous_mode is False
    assert classify_guarded_command(command, config) == "confirm"


def test_project_allow_does_not_override_a_global_block(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "block"}})
    write(p, {"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}})
    assert classify_guarded_command("git push", load_runtime_guardrails_config(str(project), env)) == "block"


def test_project_confirm_tightens_a_global_allow(homes):
    _, project, env, g, p = homes
    write(g, {"guardedCommands": {"gitPush": "allow"}})
    assert classify_guarded_command("git push", load_runtime_guardrails_config(str(project), env)) == "allow"
    write(p, {"guardedCommands": {"gitPush": "confirm"}})
    assert classify_guarded_command("git push", load_runtime_guardrails_config(str(project), env)) == "confirm"


def test_project_autonomous_true_keeps_global_autonomy_but_cannot_loosen_defaults(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True})
    write(p, {"autonomousMode": True, "guardedCommands": {"npmPublish": "allow", "gitRebase": "allow"}})
    config = load_runtime_guardrails_config(str(project), env)
    assert config.autonomous_mode is True
    assert classify_guarded_command("npm publish", config) == "block"
    assert classify_guarded_command("git rebase main", config) == "confirm"
    assert classify_guarded_command("git push", config) == "allow"


def test_project_config_turning_autonomy_off_keeps_an_explicit_global_block(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "block"}})
    write(p, {})
    assert classify_guarded_command("git push", load_runtime_guardrails_config(str(project), env)) == "block"


def test_project_config_turning_autonomy_off_keeps_a_default_global_block(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True})
    write(p, {})
    assert classify_guarded_command("npm publish", load_runtime_guardrails_config(str(project), env)) == "block"


def test_explicit_block_is_honoured_outside_autonomous_mode():
    assert classify_guarded_command("git push", Config(False, {"gitPush": "block"})) == "block"


def test_a_project_config_is_never_less_strict_than_the_global_one_alone(homes):
    import random

    _, project, env, g, p = homes
    rng = random.Random(6)
    commands = {"gitPush": "git push", "gitRebase": "git rebase main", "gitBranchDeleteForce": "git branch -D x", "npmPublish": "npm publish"}
    rank = ["allow", "confirm", "block"].index

    def draw():
        cfg = {}
        if (auto := rng.choice([True, False, None])) is not None:
            cfg["autonomousMode"] = auto
        cmds = {k: v for k in commands if (v := rng.choice(["allow", "confirm", "block", None]))}
        return {**cfg, "guardedCommands": cmds}

    for _ in range(500):
        gc, pc = draw(), draw()
        write(g, gc)
        alone = load_runtime_guardrails_config(str(project), env)
        write(p, pc)
        both = load_runtime_guardrails_config(str(project), env)
        p.unlink()
        for command in commands.values():
            a, b = classify_guarded_command(command, alone), classify_guarded_command(command, both)
            assert rank(b) >= rank(a), (gc, pc, command, a, b)


def test_project_config_without_autonomous_mode_turns_global_autonomy_off(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True})
    write(p, {})
    config = load_runtime_guardrails_config(str(project), env)
    assert config.autonomous_mode is False
    # the global side's own default (gitPush allow) is kept: the project never loosens, and an empty project does not tighten either
    assert classify_guarded_command("git push", config) == "allow"
    assert classify_guarded_command("git rebase main", config) == "confirm"


@pytest.mark.parametrize("content", ["{ not valid json }", [1, 2, 3], "null"])
def test_invalid_or_non_object_global_json_fails_safe(homes, content):
    _, project, env, g, _ = homes
    write(g, content)
    assert load_runtime_guardrails_config(str(project), env) == OFF


def test_invalid_project_config_fails_safe_even_with_a_valid_global_one(homes):
    _, project, env, g, p = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "allow"}})
    write(p, "{ bad json }")
    assert load_runtime_guardrails_config(str(project), env) == OFF


@pytest.mark.parametrize("value", [1, "true", {}, [], None, False])
def test_autonomous_mode_needs_a_literal_true(homes, value):
    _, project, env, g, _ = homes
    write(g, {"autonomousMode": value, "guardedCommands": {}})
    assert load_runtime_guardrails_config(str(project), env).autonomous_mode is False


def test_unknown_keys_and_invalid_actions_are_ignored(homes):
    _, project, env, g, _ = homes
    write(g, {"autonomousMode": True, "guardedCommands": {"gitPush": "maybe", "piRemove": "allow", "npmPublish": "allow", "gitRebase": 3}})
    assert load_runtime_guardrails_config(str(project), env).guarded_commands == {"npmPublish": "allow"}
