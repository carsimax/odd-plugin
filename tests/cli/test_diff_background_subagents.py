"""Differential: `python -m odd_claude.cli.background_subagents` against `node dist/cli/background-subagents.js` (exit code, stdout, stderr)."""
import pytest

from cli.clikit import base_env, needs_v9_cli, run_py, run_v9
from lib.conftest import norm_prog

pytestmark = needs_v9_cli


def assert_same(name, argv, env, cwd=None, mask=None):
    """clikit.assert_same, with the Python module named in snake_case (v9 files use dashes)."""
    a, b = run_v9(name, argv, env, cwd), run_py(name.replace("-", "_"), argv, env, cwd)
    norm = (lambda t: norm_prog(t)) if mask is None else (lambda t: norm_prog(t.replace(mask, "<S>")))
    assert (a.returncode, norm(a.stdout), norm(a.stderr)) == (b.returncode, norm(b.stdout), norm(b.stderr)), f"{name} {argv}: v9 {a.stdout!r}{a.stderr!r} / py {b.stdout!r}{b.stderr!r}"
    return a

ARGVS = [[], ["--action", "status"], ["--action", "enable"], [], ["--action", "disable"], [], ["--action", "maybe"], ["--bogus"], ["--action"], ["--help"], ["--action", "--data-dir"]]


@pytest.mark.parametrize("argv", ARGVS, ids=[" ".join(a) or "no-args" for a in ARGVS])
def test_matches_v9(tmp_path, argv):
    assert_same("background-subagents", [*argv, "--data-dir", str(tmp_path / "d")] if "--data-dir" not in argv else argv, base_env(tmp_path), mask=str(tmp_path))


def test_malformed_stored_state_matches_v9(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    (d / "background-subagents.json").write_text("{garbage")
    assert_same("background-subagents", ["--data-dir", str(d)], base_env(tmp_path), mask=str(tmp_path))
