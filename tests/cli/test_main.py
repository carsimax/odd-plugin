"""The `odd-claude` console entrypoint (`odd_claude.cli.main`): dispatch to every command module, `hook <Event>`, `mcp review`, `--help`.
HOME and the data dir are sandboxed in tmp_path; the real plugin state is never touched."""
import json
import subprocess
import sys

import pytest
from odd_claude.cli import main as entry
from odd_claude.lib.system import CliResult

from cli.clikit import ROOT, base_env
from lib.conftest import SRC

COMMANDS = ["background-subagents", "codegraph-trust", "codegraph-warm", "coordinator", "doctor", "profiles", "scratch", "setup", "skill-registry", "status", "review-mode", "stats", "retro", "tasks"]
MODULES = {c: "odd_claude.cli." + c.replace("-", "_") for c in COMMANDS}


def py(args: list[str], tmp_path, stdin: str = "", module: str = "odd_claude.cli.main", env: dict | None = None):
    return subprocess.run([sys.executable, "-m", module, *args], input=stdin, capture_output=True, text=True, timeout=60, env={**base_env(tmp_path), "PYTHONPATH": str(SRC), "ODD_CLAUDE_DATA": str(tmp_path / "data"), **(env or {})})


@pytest.mark.parametrize("command", COMMANDS)
def test_each_subcommand_dispatches_to_its_module_with_the_remaining_argv(command, monkeypatch, capsys):
    seen = []

    class Fake:
        @staticmethod
        def main():
            seen.append(list(sys.argv[1:]))
            return CliResult(3, "out", "err")

    monkeypatch.setitem(sys.modules, MODULES[command], Fake)
    monkeypatch.setattr(sys, "argv", ["odd-claude", command, "--a", "b"])
    assert entry.main() == 3
    assert seen == [["--a", "b"]]
    assert capsys.readouterr() == ("out\n", "err\n")


def test_hook_and_mcp_review_dispatch_to_their_modules(monkeypatch):
    seen = []
    for module in ("odd_claude.hooks.run", "odd_claude.mcp.review_server"):
        monkeypatch.setattr(sys.modules[module] if module in sys.modules else __import__(module, fromlist=["main"]), "main", lambda m=module: seen.append((m, list(sys.argv[1:]))) or 0)
    monkeypatch.setattr(sys, "argv", ["odd-claude", "hook", "Stop"])
    assert entry.main() == 0
    monkeypatch.setattr(sys, "argv", ["odd-claude", "mcp", "review"])
    assert entry.main() == 0
    assert seen == [("odd_claude.hooks.run", ["Stop"]), ("odd_claude.mcp.review_server", [])]


def test_hook_event_runs_the_hook_runner_fail_open(tmp_path):
    r = py(["hook", "Stop"], tmp_path, "{}")
    assert r.returncode == 0 and r.stderr == ""
    assert r.stdout == py(["Stop"], tmp_path, "{}", module="odd_claude.hooks.run").stdout


def test_mcp_review_answers_initialize_like_the_phase_3_server(tmp_path):
    msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}) + "\n"
    a, b = py(["mcp", "review"], tmp_path, msg), py([], tmp_path, msg, module="odd_claude.mcp")
    assert a.returncode == b.returncode == 0 and a.stderr == b.stderr == ""
    reply = json.loads(a.stdout)
    assert reply["id"] == 1 and reply["result"]["serverInfo"]["name"] == "odd-review"
    assert a.stdout == b.stdout


def test_module_entry_points_still_behave_as_before(tmp_path):
    r = py(["--help"], tmp_path, module="odd_claude.cli.coordinator")
    assert (r.returncode, r.stdout) == (2, "") and r.stderr == "error: usage: unknown argument --help\nusage: coordinator.js [--action on|off|status] [--data-dir <dir>]\n"
    assert py(["--action", "status"], tmp_path, module="odd_claude.cli.coordinator").stdout.startswith("coordinator mode: on (default)")


def test_command_output_and_exit_code_pass_through(tmp_path):
    r = py(["coordinator", "--action", "maybe"], tmp_path)
    assert r.returncode == 1 and r.stdout == "" and r.stderr == 'error: invalid action "maybe"; available actions: on, off, status\n'


def test_help_and_unknown_command(tmp_path):
    for args in ([], ["--help"]):
        r = py(args, tmp_path)
        assert r.returncode == 0 and r.stderr == ""
        for name in [*COMMANDS, "hook", "mcp"]:
            assert name in r.stdout
    bad = py(["bogus"], tmp_path)
    assert bad.returncode == 2 and bad.stdout == "" and bad.stderr.startswith("error: unknown command bogus\n")
    assert py(["mcp"], tmp_path).returncode == 2


def test_console_script_lists_every_subcommand(tmp_path):
    script = ROOT / ".venv" / "bin" / "odd-claude"
    if not script.is_file():
        pytest.skip("run `uv sync` to install the console script")
    r = subprocess.run([str(script), "--help"], capture_output=True, text=True, timeout=60, env=base_env(tmp_path))
    assert r.returncode == 0
    assert all(name in r.stdout for name in [*COMMANDS, "hook", "mcp"])
