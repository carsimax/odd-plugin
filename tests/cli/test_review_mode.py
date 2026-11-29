"""Port of v9 cli/review-mode.spec.ts (3 `test(` calls) plus a process-level case of the Python CLI (`python -m odd_claude.cli.review_mode`). Real temp git repos under
tmp_path; HOME and the data dir are sandboxed."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from odd_claude.cli.review_mode import USAGE, review_mode_cli


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") and k not in ("CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_ROOT")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


class Fx:
    def __init__(self, base: Path):
        self.dir = os.path.realpath(base)
        self.repo = os.path.join(self.dir, "repo")
        os.mkdir(self.repo)
        self.data = os.path.join(self.dir, "data")
        assert subprocess.run(["git", "-C", self.repo, "init", "-q", "-b", "main"], env=clean_env()).returncode == 0


@pytest.fixture
def fx(tmp_path):
    return Fx(tmp_path)


@pytest.fixture(autouse=True)
def sandbox_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for k in ("CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_DATA", "ODD_CLAUDE_HOME"):
        monkeypatch.delenv(k, raising=False)


def cli(argv, env=None, cwd=None):
    return review_mode_cli(argv, {} if env is None else env, cwd)


def test_status_defaults_to_on_is_read_only_and_names_both_sources(fx):
    r = cli(["status", "--cwd", fx.repo, "--data-dir", fx.data])
    assert r.exit_code == 0
    assert r.stderr == ""
    assert "review-driven development: on (decided by default)" in r.stdout
    import re

    assert re.search(r"global:\s+unset", r.stdout)
    assert re.search(r"clone-local:\s+unset", r.stdout)
    assert not os.path.exists(fx.data)
    assert cli([], {"CLAUDE_PLUGIN_DATA": fx.data}).exit_code == 2  # a verb is required


def test_enable_disable_per_scope_json_and_the_clone_note_when_the_global_switch_decides(fx):
    on = cli(["enable", "--cwd", fx.repo, "--data-dir", fx.data])
    assert on.exit_code == 0
    assert "review-driven development: on (decided by global)" in on.stdout
    clone_off = cli(["disable", "--scope", "clone", "--cwd", fx.repo, "--data-dir", fx.data])
    assert "off (decided by clone-local)" in clone_off.stdout
    j = cli(["status", "--json", "--cwd", fx.repo, "--data-dir", fx.data])
    assert json.loads(j.stdout) == {
        "schema": "odd-claude.review-mode/v1", "operation": "status", "scope": "both",
        "status": {"effective": "off", "source": "clone-local", "global": "on", "cloneLocal": "off", "problems": []},
    }
    assert j.stdout == '{"schema":"odd-claude.review-mode/v1","operation":"status","scope":"both","status":{"global":"on","cloneLocal":"off","problems":[],"effective":"off","source":"clone-local"}}'
    cleared = cli(["enable", "--scope", "clone", "--cwd", fx.repo, "--data-dir", fx.data])
    assert "on (decided by global)" in cleared.stdout
    cli(["disable", "--data-dir", fx.data])
    note = cli(["enable", "--scope", "clone", "--cwd", fx.repo, "--data-dir", fx.data])
    assert "off (decided by global)" in note.stdout
    assert "can only disable" in note.stdout


@pytest.mark.parametrize("argv", [["bogus"], ["enable", "--scope", "weird"], ["enable", "--scope"], ["enable", "--nope"], ["enable", "extra", "more"]])
def test_usage_errors_exit_2_and_write_nothing(fx, argv):
    r = cli([*argv, "--data-dir", fx.data])
    assert r.exit_code == 2, " ".join(argv)
    assert r.stdout == ""
    assert "usage" in r.stderr
    assert r.stderr.endswith(USAGE)
    assert r.stderr.startswith("error: ")
    assert not os.path.exists(fx.data)


def test_a_failing_write_exits_1(fx):
    no_repo = cli(["disable", "--scope", "clone", "--cwd", os.path.join(fx.repo, "..", "nowhere"), "--data-dir", fx.data])
    assert no_repo.exit_code == 1
    assert no_repo.stdout == ""
    assert no_repo.stderr.startswith("error: clone scope needs a git repository: ")
    assert not os.path.exists(fx.data)


def test_usage_messages_are_exact(fx):
    assert cli([]).stderr == f"error: a verb is required\n{USAGE}"
    assert cli(["bogus"]).stderr == f'error: unknown verb "bogus"\n{USAGE}'
    assert cli(["enable", "--scope", "weird"]).stderr == f'error: unknown scope "weird"\n{USAGE}'
    assert cli(["enable", "--scope"]).stderr == f"error: --scope needs a value\n{USAGE}"
    assert cli(["enable", "--cwd", "--json"]).stderr == f"error: --cwd needs a value\n{USAGE}"
    assert cli(["enable", "--data-dir", ""]).stderr == f"error: --data-dir needs a value\n{USAGE}"
    assert cli(["enable", "--nope"]).stderr == f"error: unknown argument --nope\n{USAGE}"
    assert cli(["enable", "a", "b"]).stderr == f"error: unexpected argument a\n{USAGE}"
    assert cli(["status", "--scope", "global"]).stderr == f"error: status reads both scopes; do not pass --scope\n{USAGE}"
    assert USAGE == "usage: odd-claude review-mode <enable|disable|status> [--scope global|clone] [--cwd <repo>] [--data-dir <dir>] [--json]"


def test_the_working_directory_defaults_to_the_process_cwd_and_env_data_dir_is_honoured(fx, monkeypatch):
    monkeypatch.chdir(fx.repo)
    r = cli(["enable"], {"ODD_CLAUDE_DATA": fx.data})
    assert r.exit_code == 0 and "on (decided by global)" in r.stdout
    assert cli(["status"], {"ODD_CLAUDE_DATA": fx.data}).stdout.startswith("review-driven development: on (decided by global)")
    assert cli(["status", "--cwd", fx.repo], {"ODD_CLAUDE_DATA": fx.dir + "/other"}).stdout.startswith("review-driven development: on (decided by default)")


# ---- process level ----


def run_cli(argv, env):
    r = subprocess.run([sys.executable, "-m", "odd_claude.cli.review_mode", *argv], capture_output=True, text=True, env=env, timeout=60)
    return r.returncode, r.stdout, r.stderr


def test_a_failing_global_write_exits_1_with_the_documented_prefix(tmp_path):
    """`ReviewModeError` wraps the OS error: the CLI exits 1 with `error: cannot write the global review mode: ` and then the runtime's own text."""
    f = Fx(tmp_path)
    Path(f.data).write_text("a regular file where the data dir should be")
    env = {**clean_env(), "HOME": str(tmp_path), "ODD_CLAUDE_DATA": f.data}
    code, out, err = run_cli(["enable", "--cwd", f.repo], env)
    assert code == 1 and out == ""
    assert err.startswith("error: cannot write the global review mode: ")
