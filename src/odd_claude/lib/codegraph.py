"""codegraph warm-up (R13), port of v9 lib/codegraph.ts. Upstream never indexes implicitly: `init` is an explicit operation.
Here: sync an index that already exists; `init` only with ODD_CLAUDE_CODEGRAPH_INIT=1; ODD_CLAUDE_NO_CODEGRAPH_WARMUP=1 disables
it; never in a home/broad directory. Needs explicit trust (R1-001): a `.codegraph/` dir is repository content, so it alone never
warms up (see codegraph_trust.py: per-project trust recorded by the user; no env signal).
Pure + injected: exec/has_index/log are provided by the caller. Never raises."""
import errno
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

SYNC_TIMEOUT_MS = 60_000
INIT_TIMEOUT_MS = 300_000


@dataclass
class ExecOutcome:
    kind: Literal["ok", "missing", "timeout", "failed"]
    detail: str | None = None


@dataclass
class WarmupDeps:
    env: Mapping[str, str | None]
    has_index: Callable[[str], bool]
    #: Explicit user trust for this project (not derivable from repository content).
    is_trusted: Callable[[str], bool]
    is_broad_dir: Callable[[str], bool]
    exec: Callable[[str, list[str], dict], ExecOutcome]  # (cmd, args, {"cwd", "timeout_ms"})
    log: Callable[[str], None]
    timeout_ms: float
    #: `init` is the slow first index; defaults to timeout_ms.
    init_timeout_ms: float | None = None


@dataclass
class WarmupPlan:
    action: Literal["sync", "init", "skip"]
    reason: str


@dataclass
class WarmupResult(WarmupPlan):
    outcome: Literal["skipped", "ok", "timeout", "missing-binary", "failed"] = "skipped"


def truthy(v: str | None) -> bool:
    return v in ("1", "true", "yes", "on")


def plan_warmup(cwd: str, deps: Any) -> WarmupPlan:
    """`deps` needs `env`, `has_index`, `is_broad_dir` and `is_trusted`."""
    if truthy(deps.env.get("ODD_CLAUDE_NO_CODEGRAPH_WARMUP")):
        return WarmupPlan("skip", "opt-out")
    if deps.is_broad_dir(cwd):
        return WarmupPlan("skip", "home-or-broad-directory")
    if not deps.is_trusted(cwd):
        return WarmupPlan("skip", "untrusted")
    if deps.has_index(cwd):
        return WarmupPlan("sync", "indexed")
    if truthy(deps.env.get("ODD_CLAUDE_CODEGRAPH_INIT")):
        return WarmupPlan("init", "opt-in")
    return WarmupPlan("skip", "not-initialized")


def run_warmup(cwd: str, deps: WarmupDeps) -> WarmupResult:
    plan = plan_warmup(cwd, deps)
    if plan.action == "skip":
        return WarmupResult(plan.action, plan.reason, "skipped")
    args = ["init", "-y", cwd] if plan.action == "init" else ["sync", cwd]
    detail = ""
    try:
        timeout = (deps.timeout_ms if deps.init_timeout_ms is None else deps.init_timeout_ms) if plan.action == "init" else deps.timeout_ms
        r = deps.exec("codegraph", args, {"cwd": cwd, "timeout_ms": timeout})
        outcome = {"ok": "ok", "missing": "missing-binary", "timeout": "timeout"}.get(r.kind, "failed")
        if r.kind == "failed" and r.detail:
            detail = f" ({r.detail})"
    except Exception as err:
        outcome = "failed"
        detail = f" ({err})"
    try:
        deps.log(f"codegraph warm-up {plan.action} {outcome}{detail} cwd={cwd}")
    except Exception:
        pass  # logging must never break the warm-up
    return WarmupResult(plan.action, plan.reason, outcome)


def real_has_index(cwd: str) -> bool:
    return os.path.exists(os.path.join(cwd, ".codegraph"))


def is_broad_directory(cwd: str, home: str | None = None) -> bool:
    home = os.path.expanduser("~") if home is None else home
    a = os.path.abspath(cwd)
    return a == os.path.abspath(home) or a == "/"


def real_warmup_exec(cmd: str, args: list[str], o: dict) -> ExecOutcome:
    """Real exec with a hard timeout: ENOENT -> missing, killed by the timeout -> timeout. `o` = {"cwd", "timeout_ms"}."""
    try:
        r = subprocess.run([cmd, *args], cwd=o["cwd"], timeout=o["timeout_ms"] / 1000, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return ExecOutcome("missing")
    except subprocess.TimeoutExpired:
        return ExecOutcome("timeout")
    except OSError as e:
        return ExecOutcome("failed", f"spawnSync {cmd} {errno.errorcode.get(e.errno or 0, e)}")
    if r.returncode == -9:
        return ExecOutcome("timeout")
    if r.returncode == 0:
        return ExecOutcome("ok")
    return ExecOutcome("failed", f"exit {r.returncode if r.returncode >= 0 else 'null'}")
