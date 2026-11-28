"""SessionStart integrations: skill-registry refresh (R53) and codegraph warm-up launch (R13), port of v9
lib/session-integrations.ts. Nothing here may break or slow session start: the hook only does cheap checks (a stat, a small file
read) and launches detached children for the real work. Each child is guarded by an in-flight lock (<dataDir>/locks, keyed by
kind + project) so repeated SessionStart events never spawn overlapping runs."""
import dataclasses
import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from .codegraph import INIT_TIMEOUT_MS, is_broad_directory, plan_warmup, real_has_index, truthy
from .codegraph_trust import is_trusted_project
from .lock import LockOptions, acquire_lock, lock_path, release_lock, set_lock_pid
from .pid import is_pid_alive
from .root import module_root
from .skill_registry import NO_REGISTRY_ENV, peek_registry
from .state import StateOptions, resolve_data_dir

WARMUP_STALE_MS = INIT_TIMEOUT_MS + 60_000
REGISTRY_STALE_MS = 120_000


@dataclass
class IntegrationDeps:
    home: str
    env: Mapping[str, str | None]
    has_index: Callable[[str], bool]
    is_broad_dir: Callable[[str], bool]
    #: Explicit user trust for the warm-up (never derived from repository content).
    is_trusted: Callable[[str], bool]
    #: Starts the warm-up detached from the hook; must return immediately.
    launch_warmup: Callable[[str], None]
    #: Starts the registry refresh detached from the hook; must return immediately.
    launch_registry_refresh: Callable[[str], None]
    log: Callable[[str], None]


def run_session_integrations(cwd: str, deps: IntegrationDeps) -> dict:
    """Returns {"extraLines": [...]} like v9."""
    extra_lines: list[str] = []
    try:
        if not truthy(deps.env.get(NO_REGISTRY_ENV)) and not deps.is_broad_dir(cwd):
            # The refresh (scan + git tracking check) runs in a detached child; the line reflects the registry on disk now.
            known = peek_registry(cwd)
            if known:
                n = known["skillCount"]
                noun = f"{n} skill{'' if n == 1 else 's'}"
                extra_lines.append(
                    f"Skill registry: {known['registryPath']} ({noun}) indexes project, user and plugin skills by trigger and path; "
                    "read it when delegating and pass exact SKILL.md paths to subagents."
                )
            deps.launch_registry_refresh(cwd)
    except Exception as err:
        deps.log(f"skill registry refresh launch failed: {err}")
    try:
        plan = plan_warmup(cwd, deps)
        if plan.action != "skip":
            deps.launch_warmup(cwd)
    except Exception as err:
        deps.log(f"codegraph warm-up launch failed: {err}")
    return {"extraLines": extra_lines}


@dataclass
class LaunchCtx:
    data_dir: str | None
    env: Mapping[str, str | None]
    #: Spawns `args` (script name + arguments) detached and returns the child pid.
    spawn_child: Callable[[list[str], dict], int | None]
    now: Callable[[], float] | None = None
    is_alive: Callable[[object], bool] | None = None


def launch_locked(kind: Literal["warm", "registry"], cwd: str, ctx: LaunchCtx) -> Literal["launched", "locked", "no-data-dir"]:
    """Takes the in-flight lock for (kind, cwd) and spawns; "locked" when a live, fresh run exists. Raises if the spawn fails (lock released)."""
    if not ctx.data_dir:
        return "no-data-dir"
    path = lock_path(ctx.data_dir, kind, cwd)
    stale_ms = WARMUP_STALE_MS if kind == "warm" else REGISTRY_STALE_MS
    if not acquire_lock(path, os.getpid(), LockOptions(stale_ms=stale_ms, now=ctx.now, is_alive=ctx.is_alive)):
        return "locked"
    try:
        args = ["codegraph-warm.js", cwd] if kind == "warm" else ["skill-registry.js", "--cwd", cwd]
        pid = ctx.spawn_child(args, {**ctx.env, "ODD_CLAUDE_DATA": ctx.data_dir})
        if pid is None:
            raise RuntimeError("no child pid")
        set_lock_pid(path, pid, ctx.now)
    except BaseException:
        release_lock(path, os.getpid())
        raise
    return "launched"


def real_spawn_child(args: list[str], env: Mapping[str, str | None]) -> int | None:
    """Real detached spawn of the `odd_claude.cli.<name>` module (v9: dist/cli/<name>.js); the hook never waits for it."""
    name, *rest = args
    module = "odd_claude.cli." + name.removesuffix(".js").replace("-", "_")
    try:
        found = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        found = False
    clean_env = {k: v for k, v in env.items() if v is not None}
    if not found:
        # shortcut: falls back to the v9 node CLI until Phase 5 ports <name>; remove in Phase 5
        script = os.path.join(module_root(), "dist", "cli", name)
        node = shutil.which("node", path=clean_env.get("PATH"))
        if not os.path.exists(script) or node is None:
            raise FileNotFoundError(f"{name} not found")
        return subprocess.Popen([node, script, *rest], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=clean_env).pid
    child = subprocess.Popen([sys.executable, "-m", module, *rest], start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={k: v for k, v in env.items() if v is not None})
    return child.pid


def real_integration_deps(home: str, env: Mapping[str, str | None], log: Callable[[str], None], opts: StateOptions | None = None) -> IntegrationDeps:
    opts = dataclasses.replace(opts or StateOptions(), env=env)
    try:
        data_dir: str | None = resolve_data_dir(opts)
    except Exception:
        data_dir = None
    ctx = LaunchCtx(data_dir, env, real_spawn_child, is_alive=is_pid_alive)

    def launch(kind: Literal["warm", "registry"], label: str) -> Callable[[str], None]:
        def go(cwd: str) -> None:
            if launch_locked(kind, cwd, ctx) == "no-data-dir":
                log(f"{label} not launched: no data dir for the in-flight lock")
        return go

    return IntegrationDeps(
        home=home, env=env, has_index=real_has_index, is_broad_dir=lambda cwd: is_broad_directory(cwd, home),
        is_trusted=lambda cwd: is_trusted_project(cwd, env, opts), launch_warmup=launch("warm", "codegraph warm-up"),
        launch_registry_refresh=launch("registry", "skill registry refresh"), log=log,
    )
