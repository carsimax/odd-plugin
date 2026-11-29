"""Port of v9 cli/setup-errors.spec.ts: error text, exit codes and --help text of the setup command."""
import json
import os
import re
from pathlib import Path

import pytest
from odd_claude.cli.setup import setup_cli

IS_ROOT = hasattr(os, "getuid") and os.getuid() == 0


@pytest.fixture(autouse=True)
def sandbox_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for k in ("CLAUDE_CONFIG_DIR", "ODD_CLAUDE_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.delenv(k, raising=False)


def test_settings_pointing_to_a_directory_error_on_stderr_exit_1_dry_run_and_apply(tmp_path):
    data = str(tmp_path / "data")
    as_dir = tmp_path / "adir"
    as_dir.mkdir()
    for extra in ([], ["--apply"]):
        r = setup_cli(["--mode", "plan", *extra, "--settings", str(as_dir), "--data-dir", data], {})
        assert r.exit_code == 1 and r.stdout == ""
        assert re.match(r"error: ", r.stderr)
    assert setup_cli(["--mode", "plan", "--settings", str(as_dir), "--data-dir", data], {}).stderr == "error: EISDIR: illegal operation on a directory, read"
    assert setup_cli(["--mode", "plan", "--apply", "--settings", str(as_dir), "--data-dir", data], {}).stderr == f"error: cannot read {as_dir}: EISDIR: illegal operation on a directory, read"
    info = setup_cli(["--settings", str(as_dir), "--data-dir", data], {})
    assert info.exit_code == 1 and info.stderr.startswith("error: ")
    assert not os.path.exists(data)


@pytest.mark.skipif(IS_ROOT, reason="root reads any file")
def test_unreadable_settings_chmod_000_error_on_stderr_exit_1(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{}")
    os.chmod(f, 0o000)
    try:
        for extra in ([], ["--apply"]):
            r = setup_cli(["--mode", "plan", *extra, "--settings", str(f), "--data-dir", str(tmp_path / "data")], {})
            assert r.exit_code == 1 and r.stderr.startswith("error: ") and "EACCES: permission denied, open" in r.stderr
    finally:
        os.chmod(f, 0o600)


def test_handled_errors_go_to_stderr_as_error_message(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{}")
    r = setup_cli(["--mode", "yolo", "--settings", str(f), "--data-dir", str(tmp_path / "data")], {})
    assert r.exit_code == 1 and r.stdout == ""
    assert r.stderr.startswith("error: invalid mode")
    f.write_text("{ nope")
    r = setup_cli(["--mode", "plan", "--settings", str(f), "--data-dir", str(tmp_path / "data")], {})
    assert r.exit_code == 1 and re.match(r"error: settings file is not valid JSON \(.+\); refusing to touch it$", r.stderr)


def test_json_with_a_missing_mode_value_emits_a_json_error_object_exit_2(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{}")
    r = setup_cli(["--apply", "--json", "--settings", str(f), "--data-dir", str(tmp_path / "d"), "--mode"], {})
    assert r.exit_code == 2 and r.stderr == ""
    assert json.loads(r.stdout) == {"status": "error", "error": "usage: --mode needs a value"}
    u = setup_cli(["--bogus", "--json"], {})
    assert u.exit_code == 2 and json.loads(u.stdout) == {"status": "error", "error": "usage: unknown argument --bogus"}
    h = setup_cli(["--mode", "yolo", "--json", "--settings", str(f), "--data-dir", str(tmp_path / "d")], {})
    assert h.exit_code == 1 and h.stdout == '{\n  "status": "error",\n  "error": "invalid mode \\"yolo\\"; valid modes: default, acceptEdits, auto, plan, bypassPermissions"\n}'


def test_help_documents_exit_codes_and_the_known_limitations():
    r = setup_cli(["--help"], {})
    assert r.exit_code == 0 and r.stderr == ""
    assert re.search(r"exit codes", r.stdout, re.I) and re.search(r"reserializ", r.stdout, re.I) and re.search(r"toggle", r.stdout, re.I)
    assert r.stdout.startswith("usage: odd-claude setup [--mode default|acceptEdits|auto|plan|bypassPermissions | --deny-profile install|remove] [--apply]")
    assert r.stdout.endswith("pass an explicit backup name to pick another one.\n")
    assert setup_cli(["-h"], {}) == r
