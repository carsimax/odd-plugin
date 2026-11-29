"""Public-interface tests: the entry commands run as real processes (the implementation comes from impl.py)."""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from .impl import run as run_entry


def run(cli, args, env=None):
    return run_entry(cli, args, env={"PATH": os.environ.get("PATH", ""), **(env or {})})


def tmp() -> str:
    return tempfile.mkdtemp(prefix="odd-main-")


def test_s21_failing_action_prints_to_stderr_and_exits_nonzero():
    """S21: a failing action prints to stderr and exits non-zero (relative --data-dir)"""
    cwd = tmp()
    try:
        r = run_entry("coordinator", ["--action", "on", "--data-dir", "rel/dir"], cwd=cwd, env={"PATH": os.environ.get("PATH", "")})
        assert r.returncode != 0
        assert r.stderr != ""
    finally:
        shutil.rmtree(cwd, ignore_errors=True)


def test_s21_preserve_successful_coordinator_status():
    """S21 preserve: a successful coordinator status still exits 0 with the same output"""
    d = tmp()
    try:
        r = run("coordinator", ["--action", "status", "--data-dir", d])
        assert r.returncode == 0
        assert r.stderr == ""
        assert re.search(r"^coordinator mode: off \(default\)\n", r.stdout)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_s22_setup_reads_claude_config_dir_settings():
    """S22: setup without --settings reads <CLAUDE_CONFIG_DIR>/settings.json"""
    cfg = tmp()
    try:
        Path(cfg, "settings.json").write_text("{}")
        r = run("setup", ["--data-dir", os.path.join(cfg, "d")], {"CLAUDE_CONFIG_DIR": cfg})
        assert r.returncode == 0
        assert f"settings: {os.path.join(cfg, 'settings.json')}" in r.stdout, r.stdout
    finally:
        shutil.rmtree(cfg, ignore_errors=True)


def test_s23_status_lists_hook_events_running_the_hook_runner():
    """S23: status lists hook events from <CLAUDE_CONFIG_DIR>/settings.json running dist/hooks/run.js"""
    cfg = tmp()
    try:
        def cmd(c):
            return {"hooks": [{"type": "command", "command": c}]}

        # the hook runner command of this implementation (`-m odd_claude.hooks.run`) is listed, any other command is not
        Path(cfg, "settings.json").write_text(json.dumps({"hooks": {"SessionStart": [cmd('"/x/venv/bin/python" -m odd_claude.hooks.run SessionStart')], "Stop": [cmd("/x/other.sh")]}}))
        r = run("status", ["--data-dir", os.path.join(cfg, "d")], {"CLAUDE_CONFIG_DIR": cfg})
        assert r.returncode == 0
        assert re.search(r"^hooks: SessionStart$", r.stdout, re.M)
    finally:
        shutil.rmtree(cfg, ignore_errors=True)
