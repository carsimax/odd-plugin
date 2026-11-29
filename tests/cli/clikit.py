"""Helpers of the CLI tests (Phase 4): spawn the compiled v9 CLI and the Python one with identical argv/env and compare."""
import os
import shutil
import subprocess
import sys

import pytest

from lib.conftest import ROOT, SRC, norm_prog

V9_CLI_DIR = ROOT / "plugins" / "odd-claude" / "dist" / "cli"
needs_v9_cli = pytest.mark.skipif(shutil.which("node") is None or not (V9_CLI_DIR / "stats.js").is_file(), reason="node or plugins/odd-claude/dist/cli missing")


def base_env(home) -> dict:
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}


def run_v9(name: str, argv: list[str], env: dict, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(V9_CLI_DIR / f"{name}.js"), *argv], capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd, timeout=60)


def run_py(name: str, argv: list[str], env: dict, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", f"odd_claude.cli.{name}", *argv], capture_output=True, text=True, encoding="utf-8", env={**env, "PYTHONPATH": str(SRC)}, cwd=cwd, timeout=60)


def assert_same(name: str, argv: list[str], env: dict, cwd=None, mask: str | None = None):
    """Runs both and asserts equal exit code, stdout and stderr; returns the v9 result."""
    a, b = run_v9(name, argv, env, cwd), run_py(name, argv, env, cwd)
    norm = (lambda t: norm_prog(t)) if mask is None else (lambda t: norm_prog(t.replace(mask, "<S>")))
    assert (a.returncode, norm(a.stdout), norm(a.stderr)) == (b.returncode, norm(b.stdout), norm(b.stderr)), f"{name} {argv}: v9 {a.stdout!r}{a.stderr!r} / py {b.stdout!r}{b.stderr!r}"
    return a
