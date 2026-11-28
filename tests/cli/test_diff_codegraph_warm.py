"""Differential: `python -m odd_claude.cli.codegraph_warm` against `node dist/cli/codegraph-warm.js`: without a cwd both do nothing and exit 0; with an untrusted cwd both log a skip and exit 0."""
from cli.clikit import base_env, needs_v9_cli, run_py, run_v9

pytestmark = needs_v9_cli


def log_of(data) -> str:
    p = data / "logs" / "hooks.log"
    return p.read_text() if p.is_file() else ""


def test_no_argument_matches_v9(tmp_path):
    a, b = run_v9("codegraph-warm", [], base_env(tmp_path)), run_py("codegraph_warm", [], base_env(tmp_path))
    assert (a.returncode, a.stdout, a.stderr) == (b.returncode, b.stdout, b.stderr) == (0, "", "")


def test_untrusted_project_is_skipped_the_same_way(tmp_path):
    proj = tmp_path / "proj"
    (proj / ".codegraph").mkdir(parents=True)
    out = []
    for run, name, cmd in ((run_v9, "v9", "codegraph-warm"), (run_py, "py", "codegraph_warm")):
        data = tmp_path / name
        r = run(cmd, [str(proj)], {**base_env(tmp_path), "ODD_CLAUDE_DATA": str(data)})
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
        out.append([ln.split(" ", 1)[1] if " " in ln else ln for ln in log_of(data).splitlines()])
    assert out[0] == out[1]
