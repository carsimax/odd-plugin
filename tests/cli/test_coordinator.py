"""Port of v9 cli/coordinator.spec.ts (7 `test(` calls); in-process, state in tmp_path."""
import hashlib
import os

from odd_claude.cli.coordinator import coordinator_cli
from odd_claude.lib.context import read_delegation_mode
from odd_claude.lib.state import StateOptions


def mode(d) -> str:
    return read_delegation_mode(StateOptions(data_dir=str(d)))


def test_status_default_and_explicit_report_on_when_nothing_is_stored_and_write_nothing(tmp_path):
    for argv in (["--data-dir", str(tmp_path)], ["--action", "status", "--data-dir", str(tmp_path)]):
        r = coordinator_cli(argv, {})
        assert r.exit_code == 0 and r.stderr == ""
        assert "coordinator mode: off (default)" in r.stdout
        assert "available actions: on, off, status" in r.stdout
    assert mode(tmp_path) == "organic" and os.listdir(tmp_path) == []


def test_off_then_on_store_the_mode_and_status_reflects_it(tmp_path):
    off = coordinator_cli(["--action", "off", "--data-dir", str(tmp_path)], {})
    assert off.exit_code == 0 and "coordinator mode set to: off" in off.stdout and "next session start" in off.stdout
    assert mode(tmp_path) == "organic"
    assert "coordinator mode: off (stored)" in coordinator_cli(["--data-dir", str(tmp_path)], {}).stdout
    on = coordinator_cli(["--action", "on"], {"CLAUDE_PLUGIN_DATA": str(tmp_path)})
    assert on.exit_code == 0 and "coordinator mode set to: on" in on.stdout
    assert mode(tmp_path) == "full"


def test_output_never_claims_enforcement(tmp_path):
    r = coordinator_cli(["--action", "on", "--data-dir", str(tmp_path)], {})
    assert "prompt rule" in r.stdout and "no hook blocks edits" in r.stdout


def test_invalid_action_exits_1_and_leaves_the_stored_mode(tmp_path):
    coordinator_cli(["--action", "off", "--data-dir", str(tmp_path)], {})
    r = coordinator_cli(["--action", "maybe", "--data-dir", str(tmp_path)], {})
    assert (r.exit_code, r.stdout) == (1, "")
    assert r.stderr == 'error: invalid action "maybe"; available actions: on, off, status'
    assert mode(tmp_path) == "organic"


def test_corrupt_delegation_json_reads_as_default_and_uppercase_action_is_rejected_without_touching_it(tmp_path):
    f = tmp_path / "delegation.json"
    f.write_text("{garbage")
    before = hashlib.sha256(f.read_bytes()).hexdigest()
    st = coordinator_cli(["--data-dir", str(tmp_path)], {})
    assert st.exit_code == 0 and st.stdout.startswith("coordinator mode: off (default)")
    r = coordinator_cli(["--action", "ON", "--data-dir", str(tmp_path)], {})
    assert (r.exit_code, r.stdout) == (1, "") and r.stderr.startswith('error: invalid action "ON"')
    assert hashlib.sha256(f.read_bytes()).hexdigest() == before


def test_usage_errors_exit_2_for_unknown_flag_and_missing_value():
    for argv in (["--bogus"], ["--action"]):
        r = coordinator_cli(argv, {})
        assert r.exit_code == 2 and r.stdout == ""
        assert r.stderr.endswith("usage: odd-claude coordinator [--action on|off|status] [--data-dir <dir>]")


def test_set_without_a_data_dir_flag_or_env_writes_to_odd_claude_home_data(tmp_path):
    r = coordinator_cli(["--action", "off"], {"ODD_CLAUDE_HOME": str(tmp_path)})
    assert r.exit_code == 0
    assert mode(tmp_path / "data") == "organic"
