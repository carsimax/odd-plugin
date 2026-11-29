"""The background-subagents CLI (no v9 spec): actions, state written, usage and invalid-action errors; parity is in test_diff_background_subagents."""
import os

from odd_claude.cli.background_subagents import background_subagents_cli
from odd_claude.lib.background_subagents import read_background_subagents
from odd_claude.lib.state import StateOptions


def test_status_is_read_only_and_enable_disable_store_the_policy(tmp_path):
    d = ["--data-dir", str(tmp_path)]
    st = background_subagents_cli(d, {})
    assert st.exit_code == 0 and st.stdout.endswith("\navailable actions: enable, disable, status") and os.listdir(tmp_path) == []
    on = background_subagents_cli(["--action", "enable", *d], {})
    assert on.exit_code == 0 and on.stdout.startswith("background subagents set to: on\n")
    assert read_background_subagents(StateOptions(data_dir=str(tmp_path))) == "on"
    assert background_subagents_cli(["--action", "disable", *d], {}).stdout.startswith("background subagents set to: off")


def test_errors_leave_state_untouched(tmp_path):
    d = ["--data-dir", str(tmp_path)]
    bad = background_subagents_cli(["--action", "maybe", *d], {})
    assert (bad.exit_code, bad.stdout) == (1, "") and bad.stderr == 'error: invalid action "maybe"; available actions: enable, disable, status'
    for argv in (["--bogus"], ["--action"]):
        r = background_subagents_cli(argv, {})
        assert r.exit_code == 2 and r.stderr.endswith("usage: odd-claude background-subagents [--action enable|disable|status] [--data-dir <dir>]")
    assert os.listdir(tmp_path) == []
