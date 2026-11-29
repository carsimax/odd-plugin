"""Per-journey sandbox: temp HOME, temp git repo (one commit), optional bare origin, and a PATH with shims.
`git` on the sandbox PATH counts every invocation then execs the real git; `claude` is a fake that counts its run and synthesizes the
reviewer result a prompt asks for (odd's or the upstream CLI's) from a verdict plan, so no model ever runs. Setup itself uses the real
git directly and is never counted."""
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VERDICT_FILE = "odd-bench-verdicts.json"  # the verdict plan the fake reviewer reads from `$HOME/odd-bench-verdicts.json` (HOME survives the reviewer env allowlist)


@dataclass
class Sandbox:
    root: str
    home: str
    repo: str
    data_dir: str  # ODD_CLAUDE_DATA inside the sandbox: RDD mode and session state live here, never in the real user's
    env: dict[str, str]  # built from scratch (nothing inherited but PATH's tail and TMPDIR): own HOME, config/data/cache dirs, shimmed PATH, fixed git identity
    set_verdicts: Callable[[dict[str, Any]], None]  # writes the verdict plan the fake reviewer follows: {"findings": {lens: [...]}, "validatorPasses": bool}
    git: Callable[[Sequence[str]], str]  # uncounted real git inside the repo (journey setup and assertions)
    count_git: Callable[[], int]
    count_model_runs: Callable[[], int]
    reset_counters: Callable[[], None]  # forgets counts so far (called after journey setup)
    cleanup: Callable[[], None]
    origin: str | None = None


def install_counting_shim(bin_dir: str, name: str, log_file: str, *, forward_to: str | None = None, canned: str | None = None) -> str:
    """Writes an executable `name` into `bin_dir` that appends a line to `log_file`, then execs `forward_to` or prints `canned`."""
    body = f'exec {shlex.quote(forward_to)} "$@"' if forward_to is not None else f"printf '%s\\n' {shlex.quote(canned or '')}\nexit 0"
    path = os.path.join(bin_dir, name)
    Path(path).write_text(f"#!/bin/sh\necho {shlex.quote(name)} >> {shlex.quote(log_file)}\n{body}\n", encoding="utf-8")
    os.chmod(path, 0o755)
    return path


def install_reviewer_shim(bin_dir: str, log_file: str, plan_file: str) -> str:
    """Writes the fake `claude`: a launcher for `odd_bench.fake_claude` (the python that runs the bench, no model, no network)."""
    here = str(Path(__file__).resolve().parents[1])
    path = os.path.join(bin_dir, "claude")
    Path(path).write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {here!r})\nfrom odd_bench.fake_claude import main\nsys.exit(main({log_file!r}, {plan_file!r}))\n", encoding="utf-8")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _lines(path: str) -> int:
    return len([x for x in Path(path).read_text(encoding="utf-8").split("\n") if x]) if os.path.exists(path) else 0


def create_sandbox(origin: bool = False) -> Sandbox:
    root = tempfile.mkdtemp(prefix="odd-bench-")
    # Everything after the directory exists can fail (no git, a full disk): the half-built sandbox is removed before the error propagates.
    try:
        home, repo, bin_dir, logs = (os.path.join(root, d) for d in ("home", "repo", "bin", "logs"))
        data_dir, claude_config, xdg = os.path.join(root, "plugin-data"), os.path.join(root, "claude-config"), os.path.join(root, "xdg")
        for d in (home, repo, bin_dir, logs, data_dir, claude_config, *(os.path.join(xdg, s) for s in ("config", "data", "cache", "state"))):
            os.makedirs(d, exist_ok=True)
        base_path = os.environ.get("PATH", "/usr/bin:/bin")
        real_git = shutil.which("git", path=base_path)
        if real_git is None:
            raise FileNotFoundError("git not found on PATH")
        git_log, claude_log = os.path.join(logs, "git.log"), os.path.join(logs, "claude.log")
        install_counting_shim(bin_dir, "git", git_log, forward_to=real_git)
        plan_file = os.path.join(home, VERDICT_FILE)
        install_reviewer_shim(bin_dir, claude_log, plan_file)
        identity = {"GIT_AUTHOR_NAME": "odd-bench", "GIT_AUTHOR_EMAIL": "bench@example.invalid", "GIT_COMMITTER_NAME": "odd-bench", "GIT_COMMITTER_EMAIL": "bench@example.invalid"}
        # Built from scratch: no ANTHROPIC_*/CLAUDE_*/AWS_* or any other parent variable leaks in; every config/data/cache location is inside the sandbox.
        env: dict[str, str] = {
            "HOME": home, "PATH": f"{bin_dir}:{base_path}", "LANG": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.path.join(home, ".gitconfig"),
            "ODD_CLAUDE_DATA": data_dir, "CLAUDE_CONFIG_DIR": claude_config, "XDG_CONFIG_HOME": os.path.join(xdg, "config"), "XDG_DATA_HOME": os.path.join(xdg, "data"),
            "XDG_CACHE_HOME": os.path.join(xdg, "cache"), "XDG_STATE_HOME": os.path.join(xdg, "state"), **identity,
        }
        if os.environ.get("TMPDIR"):
            env["TMPDIR"] = os.environ["TMPDIR"]

        def raw_git(args: Sequence[str], cwd: str = repo) -> str:
            r = subprocess.run([real_git, *args], cwd=cwd, env={**env, "PATH": base_path}, capture_output=True, text=True, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"git {' '.join(args)} failed ({r.returncode}): {r.stderr.strip()}")
            return r.stdout

        raw_git(["init", "-q", "-b", "main"])
        Path(repo, "README.md").write_text("# sandbox\n", encoding="utf-8")
        raw_git(["add", "README.md"])
        raw_git(["commit", "-q", "-m", "bench: initial"])
        origin_path: str | None = None
        if origin:
            origin_path = os.path.join(root, "origin.git")
            raw_git(["init", "-q", "--bare", "-b", "main", origin_path], root)
            raw_git(["remote", "add", "origin", origin_path])
            raw_git(["push", "-q", "origin", "main"])

        def reset_counters() -> None:
            for f in (git_log, claude_log):
                Path(f).write_text("", encoding="utf-8")

        reset_counters()
        return Sandbox(
            root=root, home=home, repo=repo, data_dir=data_dir, env=env, origin=origin_path,
            set_verdicts=lambda plan: Path(plan_file).write_text(json.dumps(plan), encoding="utf-8"),
            git=raw_git, count_git=lambda: _lines(git_log), count_model_runs=lambda: _lines(claude_log), reset_counters=reset_counters,
            cleanup=lambda: shutil.rmtree(root, ignore_errors=True),
        )
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
