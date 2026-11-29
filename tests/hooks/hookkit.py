"""Shared helpers of the hook tests (Phase 4): in-process dispatch against a sandboxed data dir, spawning the Python entry
(`python -m odd_claude.hooks.run <Event>`) and the compiled v9 entry (`node plugins/odd-claude/dist/hooks/run.js <Event>`) on identical
sandboxed state, git fixtures, and a normalizer for comparing two data dirs. Nothing here touches the real HOME, `~/.claude` or the real data dir."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from odd_claude.hooks.run import run_hook
from odd_claude.lib.state import StateOptions

from lib.conftest import ROOT as REPO_ROOT
from lib.conftest import norm_prog

SRC = REPO_ROOT / "src"
V9_RUN = REPO_ROOT / "plugins" / "odd-claude" / "dist" / "hooks" / "run.js"
V9_CLI = REPO_ROOT / "plugins" / "odd-claude" / "dist" / "cli"
needs_v9 = pytest.mark.skipif(shutil.which("node") is None or not V9_RUN.is_file(), reason="node or plugins/odd-claude/dist/hooks/run.js missing")

#: The env of an in-process hook call (never the real one): no skill-registry refresh and no codegraph warm-up are launched.
SAFE_ENV = {"CLAUDE_PLUGIN_ROOT": "/r/odd", "ODD_CLAUDE_NO_SKILL_REGISTRY": "1", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}


def clean_git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def git(cwd, *args: str) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", "-C", str(cwd), *args], env=clean_git_env(), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout


def hook(event: str, inp, data, env: dict | None = None, raw: str | None = None, **opts):
    """In-process `run_hook`: returns a RunResult (`exit_code`, `stdout`)."""
    stdin = raw if raw is not None else json.dumps(inp)
    return run_hook(event, stdin, StateOptions(data_dir=str(data), env={**SAFE_ENV, **(env or {})}), **opts)


def result(exit_code: int = 0, stdout: str = "") -> tuple[int, str]:
    return exit_code, stdout


def pair(r) -> tuple[int, str]:
    return r.exit_code, r.stdout


SILENT = (0, "")


def status_of(data, session: str) -> dict:
    return json.loads(Path(data, "status", f"{session}.json").read_text(encoding="utf-8"))


def log_text(data) -> str:
    p = Path(data, "logs", "hooks.log")
    return p.read_text(encoding="utf-8") if p.exists() else ""


def log_lines(data) -> list[str]:
    """The hook log without its timestamps."""
    return [re.sub(r"^\S+ ", "", line) for line in log_text(data).split("\n") if line != ""]


def session_state(data, session: str) -> dict:
    return json.loads(Path(data, "sessions", f"{session}.json").read_text(encoding="utf-8"))["data"]


# ---- spawning the two entries ----


def spawn_env(data, home, extra: dict | None = None) -> dict:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "ODD_CLAUDE_DATA": str(data), "GIT_CONFIG_NOSYSTEM": "1", "ODD_CLAUDE_NO_SKILL_REGISTRY": "1", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}
    env.update(extra or {})
    return {k: v for k, v in env.items() if v is not None}


def run_py(event: str, stdin: str, env: dict, cwd=None, timeout: float = 60) -> subprocess.CompletedProcess:
    env = {**env, "PYTHONPATH": str(SRC)}
    return subprocess.run([sys.executable, "-m", "odd_claude.hooks.run", event], input=stdin, capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd, timeout=timeout)


def run_v9(event: str, stdin: str, env: dict, cwd=None, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(V9_RUN), event], input=stdin, capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd, timeout=timeout)


_ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")


def _mask(v, root: str):
    if isinstance(v, dict):
        return {k: _mask(x, root) for k, x in v.items()}
    if isinstance(v, list):
        return [_mask(x, root) for x in v]
    if isinstance(v, str):
        return "<ts>" if _ISO.match(v) else v.replace(root, "<S>")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 10**11:
        return "<ts>"
    return v


def tree(data) -> dict:
    """Every file under the data dir: relative path -> parsed JSON (timestamps and the sandbox path masked) or masked text. Logs are keyed by their line count."""
    root = str(data)
    out: dict = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_dir():
            out[p.relative_to(root).as_posix() + "/"] = None
            continue
        rel = p.relative_to(root).as_posix()
        text = p.read_text(encoding="utf-8", errors="replace")
        if rel.startswith("logs/"):
            out[rel] = len([line for line in text.split("\n") if line])
            continue
        try:
            out[rel] = _mask(json.loads(text), os.path.dirname(root))
        except ValueError:
            out[rel] = _mask(text, os.path.dirname(root))
    return out


class Sandbox:
    """One of the two sides of a differential: its own dirs under `base`, identical layout (`data`, `home`, `work`)."""

    def __init__(self, base: Path, name: str):
        self.base = base / name
        self.data = self.base / "data"
        self.home = self.base / "home"
        self.work = self.base / "work"
        for d in (self.home, self.work):
            d.mkdir(parents=True)

    def norm(self, text: str) -> str:
        return norm_prog(text.replace(str(self.base), "<S>"))


def same_output(event: str, stdin, tmp_path: Path, setup=None, env: dict | None = None, cwd_key: str | None = None, compare_tree: bool = True):
    """Runs the event on v9 and on Python against two identical sandboxes; asserts equal exit code and stdout (sandbox paths masked),
    and equal data trees. `stdin` is a str, or a callable `(sandbox) -> str` for payloads that name sandbox paths. Returns (v9, py) results."""
    sides = []
    for name, runner in (("v9", run_v9), ("py", run_py)):
        sb = Sandbox(tmp_path, name)
        if setup is not None:
            setup(sb)
        payload = stdin(sb) if callable(stdin) else stdin
        r = runner(event, payload, spawn_env(sb.data, sb.home, env), cwd=sb.work)
        sides.append((sb, r))
    (a, ra), (b, rb) = sides
    assert (ra.returncode, a.norm(ra.stdout)) == (rb.returncode, b.norm(rb.stdout)), f"{event}: v9 {ra.stdout!r} / py {rb.stdout!r} (py stderr: {rb.stderr[-400:]})"
    if compare_tree and (a.data.exists() or b.data.exists()):
        assert tree(a.data) == tree(b.data), event
    return ra, rb


class Duo:
    """The two sides of a differential kept alive across several steps: each side is a Sandbox (own data dir, HOME and work dir) in which `build`
    prepared identical state. `run` sends the same event to v9 and to Python and asserts equal exit code and stdout (sandbox paths masked)."""

    def __init__(self, tmp_path: Path, build=None):
        base = Path(os.path.realpath(tmp_path))
        self.v9, self.py = Sandbox(base, "v9"), Sandbox(base, "py")
        self.sides = [(self.v9, run_v9), (self.py, run_py)]
        self.built = []
        if build is not None:
            self.built = [build(sb) for sb in (self.v9, self.py)]

    def each(self, fn):
        return [fn(sb) for sb in (self.v9, self.py)]

    def run(self, event: str, payload, env: dict | None = None, extra_env: dict | None = None):
        """`payload` is a dict, a str, or a callable `(sandbox_index, sandbox) -> dict | str`. Returns (exit code, stdout of v9)."""
        outs = []
        for i, (sb, runner) in enumerate(self.sides):
            p = payload(i, sb) if callable(payload) else payload
            stdin = p if isinstance(p, str) else json.dumps(p)
            e = spawn_env(sb.data, sb.home, env)
            e.update(extra_env or {})
            outs.append((sb, runner(event, stdin, e, cwd=sb.work)))
        (a, ra), (b, rb) = outs
        assert (ra.returncode, a.norm(ra.stdout)) == (rb.returncode, b.norm(rb.stdout)), f"{event}: v9 {ra.stdout!r} / py {rb.stdout!r} (py stderr: {rb.stderr[-400:]})"
        return ra.returncode, a.norm(ra.stdout)

    def same_tree(self, what: str = ""):
        assert tree(self.v9.data) == tree(self.py.data), what
