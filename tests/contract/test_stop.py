"""Black-box tests of the Stop hook through the hook runner entry."""
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .harness import CLEAN_ENV, git, set_review_mode
from .impl import entry, run


class Fx:
    """A repo with one commit and a high-risk workspace change (package.json)."""

    def __init__(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="odd-stop-"))
        self.data = os.path.join(self.dir, "data")
        self.repo = os.path.join(self.dir, "repo")
        os.mkdir(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        Path(self.repo, "package.json").write_text('{"name":"x"}\n')
        Path(self.repo, "README.md").write_text("# t\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "init")
        Path(self.repo, "package.json").write_text('{"name":"x","dependencies":{"left-pad":"1.0.0"}}\n')

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def test_ten_concurrent_stop_processes_exactly_one_block():
    """10 concurrent Stop processes for one session and candidate: exactly one block, every exit 0"""
    f = Fx()
    try:
        set_review_mode("enable", f)
        command, args = entry("hook-runner")

        def one(_):
            p = subprocess.run([command, *args, "Stop"], input=json.dumps({"session_id": "race", "cwd": f.repo, "stop_hook_active": False}), capture_output=True, text=True, env={**CLEAN_ENV, "CLAUDE_PLUGIN_DATA": f.data})
            return p.returncode, p.stdout

        with ThreadPoolExecutor(10) as ex:
            results = list(ex.map(one, range(10)))
        assert [r[0] for r in results] == [0] * 10
        blocks = [r for r in results if r[1].strip() != ""]
        assert len(blocks) == 1
        assert json.loads(blocks[0][1])["decision"] == "block"
    finally:
        f.cleanup()


def test_t6_fast_path_zero_git_processes_when_switch_unset_or_off():
    """T6 fast path: with the global switch recorded off (unset means the default, on) a due high-risk candidate stays silent and the Stop hook starts zero git processes"""
    f = Fx()
    try:
        rec = os.path.join(f.dir, "rec-bin")
        os.mkdir(rec)
        log = os.path.join(f.dir, "git-calls.log")
        Path(log).write_text("")
        real_git = shutil.which("git")
        Path(rec, "git").write_text(f"#!/bin/sh\necho \"$*\" >> '{log}'\nexec {real_git} \"$@\"\n")
        os.chmod(os.path.join(rec, "git"), 0o755)

        def count() -> int:
            return len([line for line in Path(log).read_text().split("\n") if line != ""])

        path = f"{rec}:{os.environ.get('PATH', '')}"

        # the shipped entry point, a fresh process per call
        def stop(session: str):
            r = run("hook-runner", ["Stop"], env={**CLEAN_ENV, "PATH": path, "CLAUDE_PLUGIN_DATA": f.data}, input=json.dumps({"session_id": session, "cwd": f.repo, "stop_hook_active": False}))
            return r.returncode, r.stdout

        unset = stop("fast-unset")  # RDD is on by default: no recorded choice still reminds
        assert json.loads(unset[1])["decision"] == "block"
        set_review_mode("disable", f)  # reads the mode back through git: not under test
        Path(log).write_text("")
        assert stop("fast-off") == (0, "")
        assert count() == 0, f"off: {Path(log).read_text()}"
        # control: global on still uses git and reminds
        set_review_mode("enable", f)
        reminded = stop("fast-on")
        assert json.loads(reminded[1])["decision"] == "block"
        assert count() > 0
    finally:
        f.cleanup()
