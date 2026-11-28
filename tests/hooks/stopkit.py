"""Stop-hook fixtures shared by test_stop.py and test_diff_stop.py: a repo with one commit and an optional workspace change."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from odd_claude.review.mode import ModeOptions, set_review_mode

from hooks.hookkit import SRC, git, hook

PKG0 = '{"name":"x"}\n'
PKG_DEP = '{"name":"x","dependencies":{"left-pad":"1.0.0"}}\n'


class Fx:
    def __init__(self, base: Path, dirty: str = "high", data=None):
        self.dir = Path(os.path.realpath(base))
        self.repo = self.dir / "repo"
        self.data = Path(data) if data is not None else self.dir / "data"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "package.json").write_text(PKG0)
        (self.repo / "README.md").write_text("# t\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "init")
        if dirty == "high":
            (self.repo / "package.json").write_text(PKG_DEP)
        if dirty == "low":
            (self.repo / "README.md").write_text("# t\n\nmore docs\n")
        self.common_dir = os.path.realpath(self.repo / ".git")

    def mode(self, verb: str, scope: str = "global") -> None:
        set_review_mode(verb, scope, str(self.repo), ModeOptions(data_dir=str(self.data)))

    def on(self) -> None:
        self.mode("enable")

    def stop(self, session: str = "s1", env: dict | None = None, **extra):
        return hook("Stop", {"session_id": session, "cwd": str(self.repo), "stop_hook_active": False, **extra}, self.data, env={"CLAUDE_PLUGIN_ROOT": None, **(env or {})})

    def with_origin(self) -> None:
        origin = self.dir / "origin.git"
        git(self.dir, "init", "-q", "--bare", "-b", "main", str(origin))
        git(self.repo, "remote", "add", "origin", str(origin))
        git(self.repo, "push", "-q", "-u", "origin", "main")
        git(self.repo, "remote", "set-head", "origin", "main")


def idle_status(data, session):
    return json.loads(Path(data, "status", f"{session}.json").read_text())["state"]
