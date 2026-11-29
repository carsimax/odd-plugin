"""Differential: `python -m odd_claude.cli.codegraph_trust` against `node dist/cli/codegraph-trust.js` (exit code, stdout, stderr)."""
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


@pytest.mark.parametrize("argv", [[], ["--action", "list"], ["--action", "trust"], [], ["--action", "trust", "--cwd", "rel/dir"], [], ["--action", "untrust"], [], ["--action", "x"], ["--bogus"], ["--cwd"], ["--help"]], ids=lambda a: " ".join(a) or "no-args")
def test_matches_v9(tmp_path, argv):
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    assert_same("codegraph-trust", [*argv, "--data-dir", str(tmp_path / "d")] if "--cwd" != argv[-1:] and "--data-dir" not in argv else argv, base_env(tmp_path), cwd=proj, mask=str(tmp_path))
