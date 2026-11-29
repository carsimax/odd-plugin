"""Helpers of the CLI tests: spawn the Python CLI module with a sandboxed env."""
import os
import subprocess
import sys

from lib.conftest import ROOT, SRC  # noqa: F401


def base_env(home) -> dict:
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}


def run_py(name: str, argv: list[str], env: dict, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", f"odd_claude.cli.{name}", *argv], capture_output=True, text=True, encoding="utf-8", env={**env, "PYTHONPATH": str(SRC)}, cwd=cwd, timeout=60)
