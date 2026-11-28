"""Differential: `python -m odd_claude.cli.coordinator` against `node dist/cli/coordinator.js` on the same argv and sandboxed data dir."""
import pytest

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli

ARGVS = [[], ["--action", "status"], ["--action", "off"], [], ["--action", "on"], ["--action", "maybe"], ["--action", "ON"], ["--bogus"], ["--action"], ["--action", ""], ["--action", "--data-dir"], ["--help"], ["-h"], ["extra"], ["--data-dir"]]


@pytest.mark.parametrize("argv", ARGVS, ids=[" ".join(a) or "no-args" for a in ARGVS])
def test_matches_v9(tmp_path, argv):
    assert_same("coordinator", [*argv, "--data-dir", str(tmp_path / "d")] if "--data-dir" not in argv else argv, base_env(tmp_path), mask=str(tmp_path))


def test_data_dir_through_the_environment_and_home_default(tmp_path):
    assert_same("coordinator", ["--action", "off"], {**base_env(tmp_path), "ODD_CLAUDE_DATA": str(tmp_path / "d")}, mask=str(tmp_path))
    assert_same("coordinator", [], {**base_env(tmp_path), "ODD_CLAUDE_HOME": str(tmp_path / "h")}, mask=str(tmp_path))
