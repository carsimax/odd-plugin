"""Black-box tests of the status line script entry."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from .impl import entry

HAS_JQ = shutil.which("jq") is not None
needs_jq = pytest.mark.skipif(not HAS_JQ, reason="jq is not installed; the status line script needs it")


def strip(s: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


INPUT = json.dumps({
    "model": {"display_name": "Opus 4.7"},
    "effort": {"level": "high"},
    "context_window": {"used_percentage": 42.5},
    "workspace": {"current_dir": "/nonexistent-dir", "repo": {"name": "demo"}},
})


class Fixture:
    def __init__(self, version: str | None = None):
        command, args = entry("statusline")
        self.command = command
        self.root = tempfile.mkdtemp(prefix="odd-sl-")
        os.mkdir(os.path.join(self.root, "statusline"))
        # The script is copied beside a fake VERSION file: the version segment is read from the script's own parent directory.
        self.script = os.path.join(self.root, "statusline", "statusline.sh")
        shutil.copyfile(args[0], self.script)
        if version:
            Path(self.root, "VERSION").write_text(version + "\n")
        self.home = tempfile.mkdtemp(prefix="odd-sl-home-")

    def run(self, inp: str = INPUT, extra_env: dict[str, str] | None = None):
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.home, **(extra_env or {})}
        return subprocess.run([self.command, self.script], input=inp, capture_output=True, text=True, env=env)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.home, ignore_errors=True)


@needs_jq
def test_status_line_shows_model_effort_ctx_and_odd_version():
    """status line shows model, effort, ctx and the odd version segment"""
    f = Fixture("1.2.3")
    try:
        r = f.run()
        assert r.returncode == 0
        out = strip(r.stdout)
        assert re.search(r"Opus 4\.7", out)
        assert re.search(r"high", out)
        assert re.search(r"ctx .* 42%", out)
        assert re.search(r"demo", out)
        assert re.search(r"odd v1\.2\.3$", out.rstrip())
    finally:
        f.cleanup()


@needs_jq
def test_status_line_omits_odd_segment_when_version_is_missing():
    """status line omits the odd segment silently when package.json is missing"""
    f = Fixture()
    try:
        r = f.run()
        assert r.returncode == 0
        assert r.stderr == ""
        assert re.search(r"Opus 4\.7", strip(r.stdout))
        assert not re.search(r"odd v", strip(r.stdout))
    finally:
        f.cleanup()


@needs_jq
def test_status_line_reads_autocompact_marker_and_prints_english_day_names():
    """status line reads the autocompact marker from CLAUDE_CONFIG_DIR/settings.json and prints English day names"""
    f = Fixture("1.0.0")
    try:
        cfg = os.path.join(f.home, "cfg")
        os.mkdir(cfg)
        Path(cfg, "settings.json").write_text(json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}}))
        inp = json.dumps({"model": {"display_name": "M"}, "context_window": {"used_percentage": 10}, "rate_limits": {"seven_day": {"used_percentage": 5, "resets_at": 1767225600}}})
        r = f.run(inp, {"CLAUDE_CONFIG_DIR": cfg})
        assert r.returncode == 0
        # 10% of 10 cells fills 1 cell, the marker at 50% sits on cell index 5.
        assert re.search(r"ctx ━─{4}┃", strip(r.stdout))
        assert re.search(r"7d .* (Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d\d/\d\d \d\d:\d\d", strip(r.stdout))
    finally:
        f.cleanup()


def test_status_line_keeps_missing_jq_fallback():
    """status line keeps the missing-jq fallback"""
    f = Fixture("1.0.0")
    try:
        r = subprocess.run([entry("statusline")[0], f.script], input=INPUT, capture_output=True, text=True, env={"PATH": "/nonexistent", "HOME": f.home})
        assert r.returncode == 0
        assert re.search(r"statusline: jq is missing", r.stdout)
    finally:
        f.cleanup()
