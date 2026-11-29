"""Port of v9 lib/deny-profile.spec.ts: the opt-in deny profile (`setup --deny-profile install|remove`), through the CLI and the pure plan."""
import json
import os
import re
from pathlib import Path

import pytest
from odd_claude.cli.setup import setup_cli
from odd_claude.lib.deny_profile import DENY_ACTIONS, DENY_PROFILE_RULES, deny_rules_in, is_deny_action, plan_deny_profile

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


def test_dry_run_shows_the_diff_and_writes_nothing_install_on_a_missing_file_creates_it(tmp_path):
    b = Box(tmp_path)
    d = b.cli("--deny-profile", "install")
    assert d.exit_code == 0
    assert re.search(r"^\+.*Bash\(git push \*\)", d.stdout, re.M)
    assert "dry run: nothing written" in d.stdout
    assert not os.path.exists(b.settings) and not os.path.exists(b.data)
    a = b.cli("--deny-profile", "install", "--apply")
    assert a.exit_code == 0, a.stderr
    assert "backup: none (no previous file)" in a.stdout
    assert b.read()["permissions"][KEY] == RULES


def test_install_keeps_foreign_keys_and_foreign_rules_backs_up_first_and_does_not_duplicate(tmp_path):
    initial = json.dumps({"model": "opus", "permissions": {"allow": ["Bash(ls)"], "defaultMode": "plan", KEY: ["Bash(rm -rf /)"]}}, indent=2) + "\n"
    b = Box(tmp_path, initial)
    a = b.cli("--deny-profile", "install", "--apply")
    assert a.exit_code == 0, a.stderr
    s = b.read()
    assert s["model"] == "opus" and s["permissions"]["allow"] == ["Bash(ls)"] and s["permissions"]["defaultMode"] == "plan"
    assert s["permissions"][KEY] == ["Bash(rm -rf /)", *RULES]
    backups = os.listdir(os.path.join(b.data, "backups"))
    assert len(backups) == 1
    assert Path(b.data, "backups", backups[0]).read_text() == initial


def test_reinstall_is_idempotent_no_diff_no_new_backup_file_bytes_unchanged(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    b.cli("--deny-profile", "install", "--apply")
    text, n = b.text(), len(os.listdir(os.path.join(b.data, "backups")))
    r = b.cli("--deny-profile", "install", "--apply")
    assert r.exit_code == 0 and r.stdout == "no changes: nothing written"
    assert b.text() == text and len(os.listdir(os.path.join(b.data, "backups"))) == n
    assert "dry run: nothing to do" in b.cli("--deny-profile", "install").stdout


def test_remove_deletes_only_the_rules_install_added_a_rule_the_user_already_had_survives_foreign_rules_stay(tmp_path):
    b = Box(tmp_path, json.dumps({"permissions": {KEY: ["Bash(git push *)", "Bash(mine)"]}}, indent=2) + "\n")
    b.cli("--deny-profile", "install", "--apply")
    assert len(b.read()["permissions"][KEY]) == len(RULES) + 1
    r = b.cli("--deny-profile", "remove", "--apply")
    assert r.exit_code == 0, r.stderr
    assert b.read()["permissions"][KEY] == ["Bash(git push *)", "Bash(mine)"]
    assert b.cli("--deny-profile", "remove", "--apply").stdout == "no changes: nothing written"


def test_remove_after_an_install_on_an_empty_file_leaves_no_empty_permissions_remove_without_install_changes_nothing(tmp_path):
    b = Box(tmp_path, '{"model":"opus"}\n')
    assert b.cli("--deny-profile", "remove", "--apply").stdout == "no changes: nothing written"
    b.cli("--deny-profile", "install", "--apply")
    b.cli("--deny-profile", "remove", "--apply")
    assert b.read() == {"model": "opus"}


def test_restore_after_install_puts_the_previous_bytes_back(tmp_path):
    original = '{\n  "model": "opus"\n}\n'
    b = Box(tmp_path, original)
    b.cli("--deny-profile", "install", "--apply")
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
        assert not re.search(rf"permissions\.{KEY}|DENY_PROFILE|deny_profile", f.read_text(encoding="utf-8")), str(f)


def test_s6_remove_after_restore_never_deletes_a_rule_the_user_re_added_by_hand(tmp_path):
    b = Box(tmp_path, json.dumps({"permissions": {KEY: ["Bash(rm *)"]}}) + "\n")
    b.cli("--deny-profile", "install", "--apply")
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
    r = b.cli("--deny-profile", "install", "--apply")
    assert r.exit_code == 1
    assert "settings were written, but ownership of the deny profile rules was not recorded" in r.stderr
    assert "left as they were" not in r.stderr
    assert re.search(r"--restore|by hand", r.stderr)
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
