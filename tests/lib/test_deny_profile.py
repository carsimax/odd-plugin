"""Port of v9 lib/deny-profile.spec.ts: the deny profile, through the CLI and the pure plan. Upstream parity (S6g) retires the profile: the CLI
`--deny-profile install` refuses (exit 1, nothing written) and only `remove` still works, so these tests seed rules written by an older
install through the library write path (`legacy_install`), which is what a previous version left on disk and in the data dir."""
import json
import os
import re
from pathlib import Path

import pytest
from odd_claude.cli.setup import setup_cli
from odd_claude.lib.deny_profile import DENY_ACTIONS, DENY_PROFILE_RULES, deny_rules_in, is_deny_action, plan_deny_profile
from odd_claude.lib.setup_fs import SetupOptions, apply_deny_profile, plan_deny

KEY = "de" + "ny"
RULES = list(DENY_PROFILE_RULES)
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def sandbox_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k in ("CLAUDE_CONFIG_DIR", "ODD_CLAUDE_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.delenv(k, raising=False)


class Box:
    def __init__(self, tmp_path, initial=None):
        self.settings = str(tmp_path / "settings.json")
        self.data = str(tmp_path / "data")
        if initial is not None:
            Path(self.settings).write_text(initial)

    def cli(self, *a):
        return setup_cli([*a, "--settings", self.settings, "--data-dir", self.data], {})

    def legacy_install(self):
        """What an older `setup --deny-profile install --apply` did: the rules in the settings file plus their ownership record."""
        return apply_deny_profile(SetupOptions(self.settings, self.data), "install")

    def read(self):
        return json.loads(Path(self.settings).read_text())

    def text(self):
        return Path(self.settings).read_text()


def test_the_profile_lists_read_and_edit_rules_for_secrets_plus_git_push_and_gh_pr_merge():
    assert RULES == [
        "Read(**/.env*)", "Read(~/.ssh/**)", "Read(~/.aws/credentials)", "Read(**/*.pem)", "Read(**/*.key)",
        "Edit(**/.env*)", "Edit(~/.ssh/**)", "Edit(~/.aws/credentials)", "Edit(**/*.pem)", "Edit(**/*.key)",
        "Bash(git push *)", "Bash(git push)", "Bash(gh pr merge *)", "Bash(gh pr merge)",
    ]
    assert list(DENY_ACTIONS) == ["install", "remove"]
    assert is_deny_action("install") and is_deny_action("remove")
    assert not any(is_deny_action(v) for v in ("Install", "", None, 1, ["install"]))


def test_install_is_retired_it_refuses_with_exit_1_and_writes_nothing_dry_run_or_apply(tmp_path):
    b = Box(tmp_path)
    for extra in ([], ["--apply"]):
        r = b.cli("--deny-profile", "install", *extra)
        assert r.exit_code == 1 and r.stdout == ""
        assert r.stderr == (
            "error: the deny profile is retired: odd-claude now blocks destructive commands and sensitive paths in its PreToolUse hook, so "
            "`--deny-profile install` no longer writes rules. Run `--deny-profile remove` to delete the rules a previous install wrote"
        )
        assert not os.path.exists(b.settings) and not os.path.exists(b.data)
    j = json.loads(b.cli("--deny-profile", "install", "--apply", "--json").stdout)
    assert j["status"] == "error" and "retired" in j["error"]


def test_the_retired_install_leaves_an_existing_settings_file_and_its_rules_untouched(tmp_path):
    initial = json.dumps({"permissions": {KEY: ["Bash(rm *)"]}}) + "\n"
    b = Box(tmp_path, initial)
    assert b.cli("--deny-profile", "install", "--apply").exit_code == 1
    assert b.text() == initial and not os.path.exists(b.data)


def test_the_help_says_install_is_retired_and_remove_still_works():
    from odd_claude.cli.setup import setup_cli as run

    h = run(["--help"], {}).stdout
    assert "--deny-profile install is retired" in h and "--deny-profile remove" in h


def test_install_keeps_foreign_keys_and_foreign_rules_backs_up_first_and_does_not_duplicate(tmp_path):
    initial = json.dumps({"model": "opus", "permissions": {"allow": ["Bash(ls)"], "defaultMode": "plan", KEY: ["Bash(rm -rf /)"]}}, indent=2) + "\n"
    b = Box(tmp_path, initial)
    a = b.legacy_install()
    assert a.status == "applied", a.error
    s = b.read()
    assert s["model"] == "opus" and s["permissions"]["allow"] == ["Bash(ls)"] and s["permissions"]["defaultMode"] == "plan"
    assert s["permissions"][KEY] == ["Bash(rm -rf /)", *RULES]
    backups = os.listdir(os.path.join(b.data, "backups"))
    assert len(backups) == 1
    assert Path(b.data, "backups", backups[0]).read_text() == initial


def test_reinstall_is_idempotent_no_diff_no_new_backup_file_bytes_unchanged(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    b.legacy_install()
    text, n = b.text(), len(os.listdir(os.path.join(b.data, "backups")))
    r = b.legacy_install()
    assert r.status == "unchanged"
    assert b.text() == text and len(os.listdir(os.path.join(b.data, "backups"))) == n
    assert plan_deny(SetupOptions(b.settings, b.data), "install").changed is False


def test_remove_deletes_only_the_rules_install_added_a_rule_the_user_already_had_survives_foreign_rules_stay(tmp_path):
    b = Box(tmp_path, json.dumps({"permissions": {KEY: ["Bash(git push *)", "Bash(mine)"]}}, indent=2) + "\n")
    b.legacy_install()
    assert len(b.read()["permissions"][KEY]) == len(RULES) + 1
    r = b.cli("--deny-profile", "remove", "--apply")
    assert r.exit_code == 0, r.stderr
    assert b.read()["permissions"][KEY] == ["Bash(git push *)", "Bash(mine)"]
    assert b.cli("--deny-profile", "remove", "--apply").stdout == "no changes: nothing written"


def test_remove_after_an_install_on_an_empty_file_leaves_no_empty_permissions_remove_without_install_changes_nothing(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    assert b.cli("--deny-profile", "remove", "--apply").stdout == "no changes: nothing written"
    b.legacy_install()
    b.cli("--deny-profile", "remove", "--apply")
    assert b.read() == {"model": "opus"}


def test_restore_after_install_puts_the_previous_bytes_back(tmp_path):
    original = '{\n  "model": "opus"\n}\n'
    b = Box(tmp_path, original)
    b.legacy_install()
    assert b.text() != original
    r = b.cli("--restore", "--apply")
    assert r.exit_code == 0, r.stderr
    assert b.text() == original


def test_invalid_arguments_are_rejected_with_exit_2_and_nothing_is_written(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    before = b.text()
    for a in (["--deny-profile"], ["--deny-profile", "bogus"], ["--deny-profile", "install", "--mode", "plan"], ["--deny-profile", "remove", "--restore"]):
        r = b.cli(*a, "--apply")
        assert r.exit_code == 2, a
        assert r.stdout == ""
        assert re.match(r"error: usage: .*\nusage: odd-claude setup", r.stderr, re.S)
    assert b.cli("--deny-profile", "bogus").stderr.split("\n")[0] == "error: usage: --deny-profile must be one of install, remove"
    assert b.cli("--deny-profile", "install", "--mode", "plan").stderr.split("\n")[0] == "error: usage: --deny-profile cannot be combined with --mode or --restore"
    assert b.text() == before and not os.path.exists(b.data)


@pytest.mark.parametrize("text", ["{ nope", '{"permissions":{"%s":"x"}}' % KEY, '{"permissions":{"%s":null}}' % KEY])
def test_a_settings_file_that_is_not_valid_json_or_whose_rule_list_is_not_an_array_is_refused_untouched(tmp_path, text):
    b = Box(tmp_path, text)
    r = b.cli("--deny-profile", "install", "--apply")
    assert r.exit_code == 1 and r.stderr.startswith("error: ")
    assert b.text() == text and not os.path.exists(b.data)


def test_existing_default_mode_subcommands_and_restore_output_are_unchanged(tmp_path):
    b = Box(tmp_path, '{\n  "model": "opus"\n}\n')
    dry = b.cli("--mode", "plan")
    assert re.search(r'^\+.*"defaultMode": "plan"', dry.stdout, re.M)
    assert dry.stdout.endswith("dry run: nothing written. Re-run with --apply to write it")
    assert re.search(r"\n\napplied\.\nbackup: .*settings\..*\.json$", b.cli("--mode", "plan", "--apply").stdout)
    assert b.cli("--mode", "plan", "--apply").stdout == "no changes: nothing written"
    assert b.cli("--apply").stderr.split("\n")[0] == "error: usage: --apply needs --mode <mode>, --deny-profile <install|remove> or --restore"
    assert re.search(r"\n\nrestored\.\nbackup: .*settings\..*\.json$", b.cli("--restore", "--apply").stdout)
    assert b.read() == {"model": "opus"}
    assert re.match(r"settings: .*\npermissions\.defaultMode: \(not set\)\navailable modes: default, acceptEdits, auto, plan, bypassPermissions\nbackups: 2", b.cli().stdout)


def test_no_python_source_outside_the_setup_modules_mentions_the_deny_profile():
    """Python counterpart of the v9 installer-plan check (the Python installer lands in Phase 6): the profile is only ever written by setup."""
    owners = {"deny_profile.py", "setup_fs.py", "setup.py"}
    for f in (ROOT / "src" / "odd_claude").rglob("*.py"):
        if f.name in owners and f.parent.name in ("lib", "cli"):
            continue
        text = f.read_text(encoding="utf-8")
        if f.name == "orchestrate.py" and f.parent.name == "installer":
            text = _without_the_retirement(text)
        assert not re.search(rf"permissions\.{KEY}|DENY_PROFILE|deny_profile", text), str(f)


def _without_the_retirement(text: str) -> str:
    """The installer may touch the profile only to retire it (S6g): its import, the call, and `retire_deny_profile`, which only ever removes."""
    start = text.index("def retire_deny_profile(")
    end = text.index("\ndef ", start + 1)
    body = text[start:end]
    assert 'apply_deny_profile(opts, "remove")' in body and '"install"' not in body
    rest = text[:start] + text[end:]
    rest = rest.replace("from ..lib.setup_fs import SetupOptions, apply_deny_profile, error_message, read_deny_owned", "")
    return rest.replace("retire_deny_profile(ctx, rep, out)", "")


def test_s6_remove_after_restore_never_deletes_a_rule_the_user_re_added_by_hand(tmp_path):
    b = Box(tmp_path, json.dumps({"permissions": {KEY: ["Bash(rm *)"]}}) + "\n")
    b.legacy_install()
    assert b.cli("--restore", "--apply").exit_code == 0
    assert b.read()["permissions"][KEY] == ["Bash(rm *)"]
    Path(b.settings).write_text(json.dumps({"permissions": {KEY: ["Bash(rm *)", "Bash(git push *)"]}}) + "\n")
    r = b.cli("--deny-profile", "remove", "--apply")
    assert r.exit_code == 0, r.stderr
    assert b.read()["permissions"][KEY] == ["Bash(rm *)", "Bash(git push *)"]


def test_s6_a_repeated_deny_profile_is_a_usage_error_and_writes_nothing(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    before = b.text()
    r = b.cli("--deny-profile", "install", "--deny-profile", "remove", "--apply")
    assert r.exit_code == 2 and r.stdout == ""
    assert r.stderr.split("\n")[0] == "error: usage: --deny-profile given more than once"
    assert b.text() == before and not os.path.exists(b.data)


def test_s6_when_the_settings_write_succeeded_but_the_ownership_record_failed_the_error_says_so(tmp_path):
    b = Box(tmp_path)
    os.makedirs(os.path.join(b.data, "setup.json"))  # state file path is a directory: only the ownership write fails
    r = b.legacy_install()
    assert r.status == "error"
    assert "settings were written, but ownership of the deny profile rules was not recorded" in r.error
    assert "left as they were" not in r.error
    assert re.search(r"--restore|by hand", r.error)
    assert b.read()["permissions"][KEY] == RULES


def test_plan_deny_profile_is_pure_it_reports_owned_rules_and_keeps_indentation():
    text = '{\n\t"permissions": {\n\t\t"allow": ["x"]\n\t}\n}\n'
    p = plan_deny_profile(text, "install", [])
    assert p.ok and p.changed and p.owned == RULES
    assert p.after.startswith('{\n\t"permissions": {\n\t\t"allow": [\n\t\t\t"x"\n\t\t],\n\t\t"%s": [\n\t\t\t"Read(**/.env*)"' % KEY)
    assert deny_rules_in(p.after) == RULES
    assert plan_deny_profile(p.after, "remove", p.owned).after == '{\n\t"permissions": {\n\t\t"allow": [\n\t\t\t"x"\n\t\t]\n\t}\n}\n'
    bad = plan_deny_profile(text, "bogus", [])
    assert not bad.ok and bad.error == 'invalid deny-profile action "bogus"; valid: install, remove'
    assert deny_rules_in("{ nope") == [] and deny_rules_in('{"permissions":{"%s":["a",1,"b"]}}' % KEY) == ["a", "b"]
