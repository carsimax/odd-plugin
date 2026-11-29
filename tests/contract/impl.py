"""The ONLY place that maps an entry name to its command (CLI by name, hook runner, MCP review server, scripts). Contract tests spawn
products through `entry`/`run` and never build a path to a product file themselves. Port of impl.testkit.ts under ODD_IMPL=py: the
Python product runs as a process of the test interpreter (`<python> -m <module>`), the release scripts from `<repo>/scripts`, the
shared `statusline.sh`. Payload files are located only through `odd_claude.lib.root.module_root()`."""
import subprocess
import sys
from pathlib import Path
from typing import Any

from odd_claude.lib.root import module_root

IMPL = "py"

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = Path(module_root())  # the payload root: agents/, hooks/, statusline/ ...
VENDOR_ROOT = REPO_ROOT / "test-fixtures" / "review" / "vendor"
INTEGRATION_ROOT = VENDOR_ROOT / "review-integration"
MIRROR_ROOT = VENDOR_ROOT / "provider-mirror" / "v1.6.0"
KILL_PRELOAD = REPO_ROOT / "tests" / "mcp" / "kill_preload.py"  # owned by tests/mcp: launched as a script, never edited here

ENTRY_NAMES = ["coordinator", "setup", "status", "review-mode", "hook-runner", "review-server", "check-naming", "stats", "retro", "statusline", "release-payload", "bump-version", "tasks", "installer"]

PYTHON = sys.executable
Entry = tuple[str, list[str]]  # (command, args)

PY_ENTRIES: dict[str, Entry] = {
    "coordinator": (PYTHON, ["-m", "odd_claude.cli.coordinator"]),
    "setup": (PYTHON, ["-m", "odd_claude.cli.setup"]),
    "status": (PYTHON, ["-m", "odd_claude.cli.status"]),
    "review-mode": (PYTHON, ["-m", "odd_claude.cli.review_mode"]),
    "hook-runner": (PYTHON, ["-m", "odd_claude.hooks.run"]),
    "stats": (PYTHON, ["-m", "odd_claude.cli.stats"]),
    "retro": (PYTHON, ["-m", "odd_claude.cli.retro"]),
    "tasks": (PYTHON, ["-m", "odd_claude.cli.tasks"]),
    "installer": (PYTHON, ["-m", "odd_claude.installer"]),
    "check-naming": (PYTHON, [str(REPO_ROOT / "scripts" / "check_naming.py")]),
    "release-payload": (PYTHON, [str(REPO_ROOT / "scripts" / "release_payload.py")]),
    "bump-version": (PYTHON, [str(REPO_ROOT / "scripts" / "bump_version.py")]),
    "statusline": ("/bin/bash", [str(PLUGIN_ROOT / "statusline" / "statusline.sh")]),  # the same shared script
    "review-server": (PYTHON, [str(REPO_ROOT / "src" / "odd_claude" / "mcp" / "__main__.py")]),  # a file path: a contract test asserts args[0] exists
}


def entry(name: str, preload: bool = False) -> Entry:
    """The command that runs entry `name`. `preload` loads the kill -9 injector (crash tests) into the review server only."""
    py = PY_ENTRIES.get(name)
    if py is None:
        raise RuntimeError(f'ODD_IMPL=py: no Python entry for "{name}" yet')
    if preload and name != "review-server":
        raise RuntimeError(f'the kill preload only applies to "review-server", not "{name}"')
    if preload:
        return (py[0], ["-P", str(KILL_PRELOAD)])
    return (py[0], list(py[1]))


def run(name: str, args: list[str], **kw: Any) -> "subprocess.CompletedProcess[str]":
    """Runs entry `name` to completion with `args` appended (`input`, `env`, `cwd`, `timeout` as subprocess.run)."""
    command, base = entry(name)
    return subprocess.run([command, *base, *args], capture_output=True, text=True, **kw)
