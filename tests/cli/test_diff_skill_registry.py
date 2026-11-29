"""Differential: `python -m odd_claude.cli.skill_registry` against `node dist/cli/skill-registry.js` on sandbox projects (exit code, stdout, stderr, file written)."""
import subprocess

import pytest

from lib.conftest import norm_prog
from cli.clikit import base_env, needs_v9_cli, run_py, run_v9

pytestmark = needs_v9_cli


def project(base, name):
    p = base / name
    (p / ".claude" / "skills" / "alpha").mkdir(parents=True)
    (p / ".claude" / "skills" / "alpha" / "SKILL.md").write_text("---\nname: alpha\ndescription: Does alpha things\n---\nbody\n")
    return p


def both(base, argv, setup=None):
    res = []
    for run, name, cmd in ((run_v9, "v9", "skill-registry"), (run_py, "py", "skill_registry")):
        p = project(base, name)
        if setup:
            setup(p)
        env = {**base_env(base / name), "CLAUDE_CONFIG_DIR": str(base / name / "cfg"), "ODD_CLAUDE_DATA": str(base / name / "data")}
        r = run(cmd, [a.replace("<P>", str(p)) for a in argv], env, cwd=p)
        reg = p / ".atl" / "skill-registry.md"
        norm = lambda t: norm_prog(t.replace(str(p), "<P>"))  # noqa: E731
        res.append((r.returncode, norm(r.stdout), norm(r.stderr), norm(reg.read_text()) if reg.is_file() else None))
    assert res[0] == res[1]
    return res[0]


@pytest.mark.parametrize("argv", [["--cwd", "<P>"], ["--cwd", "<P>", "--force"], ["--force"], [], ["--cwd"], ["--bogus"], ["--help"], ["--cwd", "--force"]], ids=lambda a: " ".join(a) or "no-args")
def test_matches_v9(tmp_path, argv):
    both(tmp_path, argv)


def test_second_run_reports_unchanged_the_same_way(tmp_path):
    both(tmp_path, ["--cwd", "<P>", "--force"])


def test_git_tracked_registry_is_skipped_unless_forced(tmp_path):
    def track(p):
        subprocess.run(["git", "init", "-q"], cwd=p, check=True)
        (p / ".atl").mkdir()
        (p / ".atl" / "skill-registry.md").write_text("tracked\n")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], cwd=p, check=True)
    assert both(tmp_path, ["--cwd", "<P>"], track)[0] == 1
