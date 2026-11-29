"""Port of v9 cli/setup.spec.ts (in-process planning and output of the setup command; the sandbox HOME never reaches `~/.claude`)."""
import hashlib
import json
import os
import re
import stat
from pathlib import Path

import pytest
from odd_claude.cli.setup import setup_cli

SAMPLE = '{\n  "model": "opus",\n  "permissions": { "allow": ["Bash(ls)"] }\n}\n'
MODES = "default, acceptEdits, auto, plan, bypassPermissions"


@pytest.fixture(autouse=True)
def sandbox_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k in ("CLAUDE_CONFIG_DIR", "ODD_CLAUDE_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.delenv(k, raising=False)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Box:
    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.settings = str(tmp_path / "settings.json")
        self.data = str(tmp_path / "data")
        Path(self.settings).write_text(SAMPLE)

    def run(self, *a, env=None, settings=None, data=True):
        extra = ["--settings", settings or self.settings] + (["--data-dir", self.data] if data else [])
        return setup_cli([*a, *extra], {} if env is None else env)


def test_dry_run_prints_the_diff_exits_0_and_writes_nothing_declined_path(tmp_path):
    b = Box(tmp_path)
    before = sha(b.settings)
    r = b.run("--mode", "plan")
    assert r.exit_code == 0 and r.stderr == ""
    assert re.search(r'^\+.*"defaultMode": "plan"', r.stdout, re.M) and "dry run" in r.stdout
    assert sha(b.settings) == before and not os.path.exists(b.data)


def test_apply_writes_then_restore_dry_shows_a_diff_and_restore_apply_restores_bytes(tmp_path):
    b = Box(tmp_path)
    before = sha(b.settings)
    a = b.run("--mode", "plan", "--apply")
    assert a.exit_code == 0 and re.search(r"backup: .*settings\..*\.json", a.stdout)
    assert sha(b.settings) != before
    dry = b.run("--restore")
    assert dry.exit_code == 0 and "dry run" in dry.stdout
    assert re.search(r"Re-run with --apply to restore .*settings\..*\.json$", dry.stdout)
    assert b.run("--restore", "--apply").exit_code == 0
    assert sha(b.settings) == before


def test_invalid_mode_exits_1_usage_errors_exit_2_no_args_lists_state_and_modes(tmp_path):
    b = Box(tmp_path)
    before = sha(b.settings)
    bad = b.run("--mode", "yolo", "--apply")
    assert bad.exit_code == 1 and "invalid mode" in bad.stderr and sha(b.settings) == before
    assert b.run("--apply").exit_code == 2
    assert setup_cli(["--bogus"], {}).exit_code == 2
    info = b.run()
    assert info.exit_code == 0 and MODES in info.stdout and sha(b.settings) == before
    assert info.stdout == f"settings: {b.settings}\npermissions.defaultMode: (not set)\navailable modes: {MODES}\nbackups: 0"
    missing = b.run(settings=str(tmp_path / "nope.json"))
    assert missing.stdout.startswith(f"settings: {tmp_path / 'nope.json'} (missing)\n")


def test_apply_without_data_dir_or_data_env_backs_up_under_odd_claude_home_data(tmp_path):
    b = Box(tmp_path)
    r = b.run("--mode", "plan", "--apply", env={"ODD_CLAUDE_HOME": str(tmp_path / "home")}, data=False)
    assert r.exit_code == 0 and '"defaultMode": "plan"' in Path(b.settings).read_text()
    assert len(os.listdir(tmp_path / "home" / "data" / "backups")) == 1


def test_json_emits_a_machine_readable_result(tmp_path):
    b = Box(tmp_path)
    r = b.run("--mode", "plan", "--json")
    o = json.loads(r.stdout)
    assert o["status"] == "dry-run" and o["changed"] is True and isinstance(o["diff"], str)
    assert list(o) == ["status", "changed", "diff"]
    info = json.loads(b.run("--json").stdout)
    assert info == {"status": "info", "settingsPath": b.settings, "currentMode": None, "modes": MODES.split(", "), "backups": []}
    assert list(info) == ["status", "settingsPath", "currentMode", "modes", "backups"]
    assert r.stdout.startswith('{\n  "status": "dry-run"')


def test_bypass_permissions_is_accepted_dry_run_shows_the_diff_plus_an_explicit_warning_and_writes_nothing_apply_writes_it(tmp_path):
    b = Box(tmp_path)
    before = sha(b.settings)
    dry = b.run("--mode", "bypassPermissions")
    assert dry.exit_code == 0
    assert re.search(r'\+.*"defaultMode": "bypassPermissions"', dry.stdout) and "WARNING: bypassPermissions" in dry.stdout and "hooks stay active" in dry.stdout
    assert sha(b.settings) == before
    js = json.loads(b.run("--mode", "bypassPermissions", "--json").stdout)
    assert "bypassPermissions" in js["warning"] and list(js) == ["status", "changed", "diff", "warning"]
    ap = b.run("--mode", "bypassPermissions", "--apply")
    assert ap.exit_code == 0 and "WARNING: bypassPermissions" in ap.stdout
    assert json.loads(Path(b.settings).read_text())["permissions"]["defaultMode"] == "bypassPermissions"
    aj = json.loads(b.run("--mode", "bypassPermissions", "--apply", "--json").stdout)
    assert list(aj) == ["status", "changed", "diff", "warning"] and aj["status"] == "unchanged" and aj["changed"] is False


def test_bypass_permissions_apply_through_a_symlink_keeps_the_link_and_the_0600_target_backups_are_0600_warning_shown(tmp_path):
    b = Box(tmp_path)
    link = tmp_path / "link.json"
    os.chmod(b.settings, 0o600)
    os.symlink(b.settings, link)
    ap = b.run("--mode", "bypassPermissions", "--apply", settings=str(link))
    assert ap.exit_code == 0 and "WARNING: bypassPermissions" in ap.stdout
    assert link.is_symlink()
    assert json.loads(Path(b.settings).read_text())["permissions"]["defaultMode"] == "bypassPermissions"
    assert stat.S_IMODE(os.stat(b.settings).st_mode) == 0o600
    files = [p for p in Path(b.data).rglob("*") if p.is_file() and re.search(r"settings\..*\.json$", p.name)]
    assert files
    for f in files:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_near_miss_invalid_modes_are_rejected_with_the_exact_error_and_leave_settings_untouched(tmp_path):
    b = Box(tmp_path)
    before = sha(b.settings)
    for m in ["dontAsk", "BypassPermissions", "bypasspermissions", "bypassPermissions "]:
        r = b.run("--mode", m, "--apply")
        assert r.exit_code == 1, m
        assert r.stderr == f'error: invalid mode "{m}"; valid modes: {MODES}'
        assert sha(b.settings) == before, m


def test_the_other_modes_carry_no_warning(tmp_path):
    r = Box(tmp_path).run("--mode", "acceptEdits")
    assert r.exit_code == 0 and "WARNING" not in r.stdout


def test_usage_errors_print_the_usage_line_and_help_wins_over_everything(tmp_path):
    b = Box(tmp_path)
    r = b.run("--mode")
    assert r.exit_code == 2 and r.stdout == ""
    assert r.stderr.startswith("error: usage: --mode needs a value\nusage: odd-claude setup [--mode default|acceptEdits")
    assert setup_cli(["--mode", "--apply"], {}).stderr.startswith("error: usage: --mode needs a value\n")
    assert setup_cli(["--restore", "--mode", "plan"], {}).stderr.startswith("error: usage: --restore and --mode are mutually exclusive\n")
    h = setup_cli(["--bogus", "-h"], {})
    assert h.exit_code == 0 and h.stdout.startswith("usage: odd-claude setup [--mode") and h.stderr == ""
