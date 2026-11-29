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
COMMANDS_ORDER = ["background-subagents", "codegraph-trust", "codegraph-warm", "coordinator", "doctor", "profiles", "retro", "review-mode", "scratch", "setup", "skill-registry", "stats", "status", "tasks", "hook", "mcp"]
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
    assert (r.returncode, r.stdout) == (2, "") and r.stderr == "error: usage: unknown argument --help\nusage: odd-claude coordinator [--action on|off|status] [--data-dir <dir>]\n"
    assert py(["--action", "status"], tmp_path, module="odd_claude.cli.coordinator").stdout.startswith("coordinator mode: off (default)")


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


INSTALLER_VERBS = ["install", "update", "uninstall", "rollback", "models", "backups", "reapply"]


@pytest.mark.parametrize("verb", INSTALLER_VERBS)
def test_installer_verbs_forward_the_verb_and_the_remaining_argv_to_the_installer(verb, monkeypatch):
    seen = []
    monkeypatch.setattr("odd_claude.installer.bin.main", lambda argv=None: seen.append(argv) or 7)
    monkeypatch.setattr(sys, "argv", ["odd-claude", verb, "--json", "--dry-run"])
    assert entry.main() == 7
    assert seen == [[verb, "--json", "--dry-run"]]


def test_an_installer_verb_runs_the_installer_end_to_end_in_a_sandbox(tmp_path):
    r = py(["uninstall", "--dry-run", "--json"], tmp_path, env={"ODD_CLAUDE_HOME": str(tmp_path / "odd"), "CLAUDE_CONFIG_DIR": str(tmp_path / "claude")})
    assert r.returncode == 0 and r.stderr == ""
    doc = json.loads(r.stdout)
    assert (doc["ok"], doc["command"], doc["dryRun"]) == (True, "uninstall", True)
    assert not (tmp_path / "odd").exists() and not (tmp_path / "claude").exists()


def test_an_installer_usage_error_exits_2_like_python_m_odd_claude_installer(tmp_path):
    a = py(["install", "--bogus"], tmp_path)
    b = py(["install", "--bogus"], tmp_path, module="odd_claude.installer")
    assert (a.returncode, a.stdout, a.stderr) == (b.returncode, b.stdout, b.stderr) and a.returncode == 2 and a.stderr.startswith("odd-claude: unknown flag --bogus\n\nUsage: odd-claude")


@pytest.mark.parametrize("flag", [[], ["--help"], ["help"]])
def test_the_usage_lists_every_command_including_the_installer_verbs(tmp_path, flag):
    r = py(flag, tmp_path)
    assert r.returncode == 0 and r.stderr == ""
    assert r.stdout == "usage: odd-claude <command> [args...]\ncommands: " + ", ".join(COMMANDS_ORDER + INSTALLER_VERBS) + "\nhook <Event> runs a hook; mcp review serves the review MCP server (stdio).\n"
    assert py(["status"], tmp_path).stdout == py([], tmp_path, module="odd_claude.cli.status").stdout


# ---------------------------------------------------------------- no arguments: the interactive installer (Phase 7)


def test_no_arguments_on_a_terminal_start_the_tui_and_flags_without_a_command_do_too(monkeypatch):
    seen = []
    monkeypatch.setattr("odd_claude.tui.main.main", lambda argv=None: seen.append(argv) or 5)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    for argv in ([], ["--source", "/x"]):
        monkeypatch.setattr(sys, "argv", ["odd-claude", *argv])
        assert entry.main() == 5
    assert seen == [[], ["--source", "/x"]]
    for argv in (["--help"], ["help"], ["-h"]):
        monkeypatch.setattr(sys, "argv", ["odd-claude", *argv])
        assert entry.main() == 0
    assert seen == [[], ["--source", "/x"]], "help keeps printing the usage"


def test_no_arguments_start_the_tui_in_a_sandbox_home_and_quit_exits_0(tmp_path):
    """Runs the real entrypoint on a pseudo-terminal; PATH holds nothing, so no real claude, gh, uv, brew or npm can run; HOME and the Claude and odd dirs are under tmp_path."""
    import os
    import pty
    import select
    import time

    home, empty_bin = tmp_path / "home", tmp_path / "bin"
    empty_bin.mkdir()
    env = {"PATH": str(empty_bin), "HOME": str(home), "CLAUDE_CONFIG_DIR": str(home / ".claude"), "ODD_CLAUDE_HOME": str(home / ".odd-claude"), "PYTHONPATH": str(SRC), "TERM": "xterm-256color", "COLUMNS": "100", "LINES": "30"}
    master, slave = pty.openpty()
    proc = subprocess.Popen([sys.executable, "-m", "odd_claude.cli.main"], stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
    os.close(slave)
    out, sent, deadline = b"", False, time.monotonic() + 60
    try:
        while proc.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                try:
                    out += os.read(master, 65536)
                except OSError:
                    break
            if not sent and b"Quit" in out:
                os.write(master, b"q")
                sent = True
        assert proc.wait(timeout=10) == 0, out.decode("utf-8", "replace")
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master)
    assert sent and b"odd-claude" in out and b"Install" in out
    assert not (home / ".claude").exists() and not (home / ".odd-claude").exists(), "opening and quitting the menu writes nothing"
