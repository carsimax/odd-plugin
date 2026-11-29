"""Installs odd-claude into one run's private config dir with the real installer (`odd-claude install --source <repository root>`), the layout that is distributed."""
import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from .isolation import RunDirs


def installer_source_error(source_dir: str) -> str | None:
    """Error text when the installer source is missing; used by the CLI check and by the installer itself."""
    if os.path.exists(os.path.join(source_dir, "pyproject.toml")):
        return None
    return f"odd-claude installer source not found at {source_dir} (missing pyproject.toml); expected the repository root of a checkout"


@dataclass
class InstallContext:
    source_dir: str
    dirs: RunDirs
    env: Mapping[str, str]
    claude_bin: str


def installer_argv(source_dir: str) -> list[str]:
    """`odd-claude install` of the checkout. Off: dependencies (no Engram or codegraph in the isolated home) and the status line (no effect in `-p`).
    Kept at the defaults: claude.ai sync stays disabled (no login in the private config), and the `@builtin` plugins stay enabled so the arm differs from `none` by odd-claude only."""
    return [sys.executable, "-m", "odd_claude.cli.main", "install", "--source", os.path.abspath(source_dir), "--yes", "--no-deps", "--no-statusline", "--keep-builtin-plugins", "--json"]


def _claude_shim(bin_dir: str, claude_bin: str) -> None:
    """The installer's `claude mcp` calls run `claude` from PATH: a shim in front of it hands them to `claude_bin`."""
    target = claude_bin if os.sep in claude_bin else shutil.which(claude_bin)
    if target is None:
        return
    os.makedirs(bin_dir, exist_ok=True)
    path = os.path.join(bin_dir, "claude")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'#!/bin/sh\nexec "{target}" "$@"\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_odd(ctx: InstallContext) -> None:
    """Runs the installer with `CLAUDE_CONFIG_DIR`, `ODD_CLAUDE_HOME` and HOME taken from `ctx.env` (the run's private dirs).
    uv builds the checkout's wheel into the private venv: its package cache is the parent's (`UV_CACHE_DIR`, or `uv cache dir`), never a copy of the home."""
    err = installer_source_error(ctx.source_dir)
    if err:
        raise RuntimeError(err)
    env = dict(ctx.env)
    bin_dir = os.path.join(ctx.dirs.root, "shim-bin")
    _claude_shim(bin_dir, ctx.claude_bin)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    for k in ("UV_CACHE_DIR", "UV_OFFLINE"):  # the parent's uv settings (the run env is built from scratch and has neither)
        if k not in env and os.environ.get(k):
            env[k] = os.environ[k]
    if "UV_CACHE_DIR" not in env:
        r = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=False, env={"PATH": os.environ.get("PATH", "")})
        if r.returncode == 0 and r.stdout.strip():
            env["UV_CACHE_DIR"] = r.stdout.strip()
    r = subprocess.run(installer_argv(ctx.source_dir), env=env, cwd=ctx.dirs.root, capture_output=True, text=True, timeout=600, check=False)
    if r.returncode != 0:
        failed = ""
        try:
            doc = json.loads(r.stdout)
            failed = "; ".join(f"{s.get('label')}: {s.get('detail')}" for s in doc.get("steps", []) if s.get("status") == "failed")
        except ValueError:
            pass
        raise RuntimeError(f"odd-claude install failed: {failed or r.stderr.strip()[:300] or 'unknown step'}")
