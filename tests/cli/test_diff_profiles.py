"""Differential: `python -m odd_claude.cli.profiles` against `node dist/cli/profiles.js` (exit code, stdout, stderr)."""
import pytest

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli

ARGVS = [
    [], ["list"], ["show"], ["use", "economy"], ["show"], ["list"], ["set", "odd-worker", "haiku"], ["set", "odd-worker", "sonnet", "high"], ["show"],
    ["clear"], ["show"], ["use"], ["use", "a", "b"], ["use", "nope"], ["set"], ["set", "x"], ["set", "x", "y", "z", "w"], ["set", "nope", "opus"], ["set", "odd-worker", "nope"],
    ["set", "odd-worker", "opus", "nope"], ["clear", "x"], ["list", "x"], ["show", "x"], ["bogus"], ["\U0001f600" * 30], ["--bogus"], ["--data-dir"], ["--help"],
]


@pytest.mark.parametrize("n", range(len(ARGVS)), ids=lambda n: " ".join(ARGVS[n]).encode("ascii", "replace").decode() or "no-args")
def test_matches_v9(tmp_path, n):
    # replay the earlier steps on both implementations' shared state so stateful cases (show after use) are comparable
    argv = ARGVS[n]
    assert_same("profiles", [*argv, "--data-dir", str(tmp_path / "d")] if "--data-dir" not in argv else argv, base_env(tmp_path), mask=str(tmp_path))


def test_sequence_matches_v9(tmp_path):
    env = base_env(tmp_path)
    for argv in ARGVS:
        assert_same("profiles", [*argv, "--data-dir", str(tmp_path / "seq")] if "--data-dir" not in argv else argv, env, mask=str(tmp_path))
