"""Full install / uninstall / update flows over the installer modules (port of v9 installer/orchestrate.ts). Pure Python with an injected runner: no UI,
so the CLI and a later TUI share it and tests drive it without a terminal. Every step reports through `on_step` and a failure is returned as a step,
never raised. A dry run plans only: read-only detection commands may run, nothing is written and no external tool mutates anything.

v10 differences: the payload comes from a source checkout (wheel built with `uv build --wheel`) or a release (wheel + payload + checksums); each staged
version gets its own venv; update re-applies through the NEW version's venv python; probes are uv and gh, not node; a rollback to a v9 layout version
(`dist/hooks/run.js`, no venv) rewrites the hooks and the odd-review MCP registration to the v9 shape, since v9's installer does not recognise ours."""
import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..lib.pid import is_pid_alive
from ..lib.setup_fs import SetupOptions, apply_deny_profile, error_message, read_deny_owned
from ..lib.version import plugin_version
from .backup import BackupInfo, list_backups, restore_backup
from .deps import DepAction, detect_deps, install_deps, plan_deps
from .extras import DEFAULT_EXTRAS, OWNED_ROOTS, ExtrasOptions, apply_extras, plan_extras, remove_extras
from .hooks_config import HooksOpts, build_hook_entries, install_hooks, uninstall_hooks
from .managed_settings import ManagedPaths, install_output_style, read_odd_state, uninstall_output_style, write_odd_state
from .manifest import ModelSelection
from .mcp import McpRunner, RunResult, apply_mcp, plan_mcp, remove_mcp
from .models import read_selection
from .payload import VenvSpec, active_version, assert_version, compare_versions, venv_ready
from .paths import InstallPaths, resolve_install_paths
from .plan import InstallOptions, InstallPlan, run_install, run_uninstall, summarize_plan, uninstall_plan, install_plan
from .plugin_migration import detect_odd_plugin, migrate_from_plugin, migrate_plugin_state, plugin_data_dir
from .release import release_repo
from .update import RollbackResult, UpdateResult, _venv_run, check_latest, download_release, extract_payload, rollback, run_update

Env = Mapping[str, str | None]
OnStep = Callable[["StepResult"], None]


@dataclass
class StepResult:
    id: str
    label: str
    #: ok | skipped | warning | failed
    status: str
    detail: str

    def to_json(self) -> dict[str, str]:
        return dataclasses.asdict(self)


@dataclass(kw_only=True)
class BaseOptions:
    env: Env
    homedir: str
    runner: McpRunner
    dry_run: bool = False


@dataclass
class FlowContext:
    paths: InstallPaths
    managed: ManagedPaths
    odd_root: str
    default_odd_home: str
    env: Env


def flow_context(env: Env, homedir: str) -> FlowContext:
    """Every path the flows touch, derived from env and home only."""
    paths = resolve_install_paths(env, homedir)
    return FlowContext(
        paths,
        ManagedPaths(os.path.join(paths.claude_dir, "settings.json"), os.path.join(paths.odd_home, "settings-state.json"), paths.backups_dir),
        paths.current_link,
        os.path.join(homedir, ".odd-claude"),
        env,
    )


def _hooks_opts(ctx: FlowContext, odd_root: str | None = None, shape: str = "v10", home: bool = True) -> HooksOpts:
    return HooksOpts(
        ctx.managed.settings_path, ctx.managed.backup_dir, odd_root or ctx.odd_root,
        ctx.paths.odd_home if home else None, ctx.default_odd_home if home else None, shape=shape,
    )


def _first_line(s: str) -> str:
    return s.strip().split("\n")[0]


# ---------------------------------------------------------------- detection


@dataclass
class Detection:
    uv: dict[str, Any]
    claude: dict[str, Any]
    gh: dict[str, bool]
    deps: dict[str, bool]
    installed_version: str | None
    #: Newest version known from the cached update check (no network); None when none is cached or it is not newer.
    update_available: str | None
    #: Ids of the odd-claude plugin install, or None when `claude plugin list` could not answer.
    plugin_ids: list[str] | None
    selection: ModelSelection
    paths: InstallPaths

    def to_json(self) -> dict[str, Any]:
        camel = {"claude_dir": "claudeDir", "odd_home": "oddHome", "versions_dir": "versionsDir", "current_link": "currentLink", "data_dir": "dataDir", "manifest_path": "manifestPath", "backups_dir": "backupsDir"}
        return {
            "uv": self.uv, "claude": self.claude, "gh": self.gh, "deps": self.deps, "installedVersion": self.installed_version, "updateAvailable": self.update_available,
            "pluginIds": self.plugin_ids, "selection": self.selection, "paths": {camel[k]: v for k, v in vars(self.paths).items()},
        }


def detect(env: Env, homedir: str, runner: McpRunner) -> Detection:
    ctx = flow_context(env, homedir)

    def code(cmd: str, args: list[str]) -> tuple[int | None, str]:
        try:
            r = runner(cmd, args, env=ctx.env)
            return r.code, _first_line(r.stdout)
        except Exception:  # noqa: BLE001
            return None, ""

    uv_code, uv_out = code("uv", ["--version"])
    claude_code, claude_out = code("claude", ["--version"])
    gh_code, _ = code("gh", ["--version"])
    auth_code = code("gh", ["auth", "status"])[0] if gh_code == 0 else None
    plugin = detect_odd_plugin(runner, ctx.env)
    installed = active_version(ctx.paths)
    cached: Any = None
    try:
        cached = read_odd_state(ctx.managed.state_path).get("update")
    except Exception:  # noqa: BLE001
        pass  # corrupt state: detection only skips the cached update hint; the flows report it
    latest = cached.get("version") if isinstance(cached, dict) and isinstance(cached.get("version"), str) else None
    return Detection(
        uv={"present": uv_code == 0, **({"version": uv_out} if uv_code == 0 and uv_out else {})},
        claude={"present": claude_code == 0, **({"version": claude_out} if claude_code == 0 and claude_out else {})},
        gh={"present": gh_code == 0, "authenticated": auth_code == 0},
        deps=detect_deps(runner, ctx.env),
        installed_version=installed,
        update_available=latest if latest is not None and installed is not None and compare_versions(latest, installed) > 0 else None,
        plugin_ids=plugin["ids"] if plugin["ok"] else None,
        selection=read_selection(ctx.paths.data_dir),
        paths=ctx.paths,
    )


# ---------------------------------------------------------------- reporting helper


class _Reporter:
    def __init__(self, on_step: OnStep | None) -> None:
        self.steps: list[StepResult] = []
        self._on_step = on_step

    def emit(self, id_: str, label: str, status: str, detail: str) -> StepResult:
        s = StepResult(id_, label, status, detail)
        self.steps.append(s)
        try:
            if self._on_step:
                self._on_step(s)
        except Exception:  # noqa: BLE001
            pass  # a UI callback must never break the flow
        return s


def _worst(states: list[str]) -> str:
    return "failed" if "failed" in states else "warning" if "warning" in states else "skipped" if states and all(s == "skipped" for s in states) else "ok"


# ---------------------------------------------------------------- extras persistence (update re-applies what the user chose)


def _saved_extras(state_path: str) -> ExtrasOptions:
    e = read_odd_state(state_path).get("extras")
    ai = e.get("claudeAi") if isinstance(e, dict) else None
    if not isinstance(e, dict) or not isinstance(e.get("statusLine"), bool) or not isinstance(ai, dict) or not all(isinstance(ai.get(k), bool) for k in ("connectors", "skills", "plugins")):
        return DEFAULT_EXTRAS
    b = e.get("builtin")
    mode = b.get("mode") if isinstance(b, dict) else None
    builtin = {"mode": "keep"} if mode == "keep" else {"mode": "subset", "ids": [str(i) for i in b["ids"]]} if mode == "subset" and isinstance(b.get("ids"), list) else {"mode": "all"}
    return ExtrasOptions(e["statusLine"], {"connectors": ai["connectors"], "skills": ai["skills"], "plugins": ai["plugins"]}, builtin)


def _save_extras(state_path: str, extras: ExtrasOptions) -> None:
    write_odd_state(state_path, {**read_odd_state(state_path), "extras": {"statusLine": extras.status_line, "claudeAi": dict(extras.claude_ai), "builtin": dict(extras.builtin)}})


# ---------------------------------------------------------------- install


@dataclass(kw_only=True)
class InstallFlowOptions(BaseOptions):
    #: Local checkout (repository root with pyproject.toml); otherwise the latest GitHub release.
    source: str | None = None
    #: None keeps the stored selection (balanced when none), so reinstalling never resets the models.
    selection: ModelSelection | None = None
    extras: ExtrasOptions | None = None
    #: Install Engram / codegraph when missing (still needs `confirm_dep`). Default True.
    deps: bool = True
    confirm_dep: Callable[[DepAction], bool] | None = None
    #: Uninstall the Claude Code plugin and carry its state over. Default True.
    migrate: bool = True
    force: bool = False


@dataclass(kw_only=True)
class FullResult:
    ok: bool
    dry_run: bool = False
    version: str | None = None
    steps: list[StepResult] = field(default_factory=list)
    #: Dry run with a local source: the file-level plan the Review screen summarizes.
    plan: InstallPlan | None = None
    summary: str | None = None


@dataclass
class _ResolvedSource:
    version: str
    detail: str
    root: str | None = None
    venv: VenvSpec | None = None


def _resolve_source(o: InstallFlowOptions, ctx: FlowContext, dry: bool, work: dict[str, str]) -> _ResolvedSource:
    if o.source is not None:
        root = os.path.abspath(o.source)
        if not os.path.exists(os.path.join(root, "pyproject.toml")):
            raise ValueError(f"--source {root} has no pyproject.toml (expected the repository root)")
        version = plugin_version(root)
        assert_version(version)
        payload = os.path.join(root, "payload")
        return _ResolvedSource(version, f"local checkout {root} (v{version})", payload, VenvSpec(wheel_source=root, run=_venv_run(o.runner, ctx.env)))
    repo = release_repo(o.env)
    state_path = None if dry else ctx.managed.state_path
    latest = check_latest(o.runner, o.env, state_path=state_path, force=o.force)
    # A cached "latest" older than the code that is running is stale (`install.sh --version X` runs X's own installer): ask GitHub instead of downgrading.
    if latest["ok"] and not o.force and compare_versions(latest["version"], plugin_version()) < 0:
        latest = check_latest(o.runner, o.env, state_path=state_path, force=True)
    if not latest["ok"]:
        raise RuntimeError(latest["error"])
    version = latest["version"]
    if dry:
        return _ResolvedSource(version, f"would download release v{version} from {repo}")
    work["dir"] = tempfile.mkdtemp(prefix="odd-install-")
    dl = download_release(o.runner, repo, version, os.path.join(work["dir"], "dl"), ctx.env)
    if not dl["ok"]:
        raise RuntimeError(dl["error"])
    ex = extract_payload(o.runner, dl["tarball"], os.path.join(work["dir"], "src"), ctx.env)
    if not ex["ok"]:
        raise RuntimeError(ex["error"])
    return _ResolvedSource(version, f"release v{version} from {repo}, checksums verified", ex["root"], VenvSpec(wheel=dl["wheel"], run=_venv_run(o.runner, ctx.env)))


INSTALL_STEPS = [
    ("migrate", "Migrate from the Claude Code plugin"),
    ("source", "Resolve the payload"),
    ("install", "Install files, models and manifest"),
    ("hooks", "Register hooks in settings.json"),
    ("output-style", "Set the odd output style"),
    ("mcp", "Register MCP servers"),
    ("extras", "Status line, claude.ai sync, builtin plugins"),
    ("deps", "External dependencies (Engram, codegraph)"),
]
_LABELS = dict(INSTALL_STEPS)


def _lock_busy(path: str) -> str:
    return f"another odd-claude install or update is running; wait for it to finish (or remove {path} if it crashed)"


def _parse_pid(text: str) -> int | None:
    m = re.match(r"\s*([+-]?\d+)", text)
    return int(m.group(1)) if m else None


def _try_lock(odd_home: str, path: str) -> Callable[[], None] | str:
    created = not os.path.exists(odd_home)
    os.makedirs(odd_home, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            with open(path, encoding="utf-8", errors="replace") as f:
                pid = _parse_pid(f.read())
            if is_pid_alive(pid):
                return _lock_busy(path)
            os.unlink(path)
            continue
        with os.fdopen(fd, "w") as f:
            f.write(f"{os.getpid()}\n")

        def release() -> None:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            if created:
                try:
                    os.rmdir(odd_home)  # a run that wrote nothing leaves no trace
                except OSError:
                    pass  # not empty: keep it

        return release
    return _lock_busy(path)


def _acquire_lock(odd_home: str) -> Callable[[], None] | str:
    """Exclusive `<odd_home>/.lock` (pid inside). Returns a release function, or the failure message when another live run holds it or the lock cannot be
    created. A dead holder's lock is replaced."""
    path = os.path.join(odd_home, ".lock")
    try:
        return _try_lock(odd_home, path)
    except Exception as err:  # noqa: BLE001
        return f"cannot create the lock {path}: {error_message(err)}"


def run_full_install(o: InstallFlowOptions, on_step: OnStep | None = None) -> FullResult:
    if o.dry_run:
        return _install_flow(o, on_step)
    release = _acquire_lock(flow_context(o.env, o.homedir).paths.odd_home)
    if isinstance(release, str):
        rep = _Reporter(on_step)
        rep.emit("lock", "Install lock", "failed", release)
        return FullResult(ok=False, steps=rep.steps)
    try:
        return _install_flow(o, on_step)
    finally:
        release()


def _install_flow(o: InstallFlowOptions, on_step: OnStep | None) -> FullResult:
    ctx = flow_context(o.env, o.homedir)
    dry = o.dry_run
    rep = _Reporter(on_step)
    steps = rep.steps
    work: dict[str, str] = {}
    extras = o.extras or DEFAULT_EXTRAS
    version: str | None = None
    plan: InstallPlan | None = None
    stopped_by: str | None = None

    def step(id_: str, status: str, detail: str) -> StepResult:
        return rep.emit(id_, _LABELS[id_], status, detail)

    def skip_rest(from_: str) -> None:
        names = [i for i, _ in INSTALL_STEPS]
        for id_, lbl in INSTALL_STEPS[names.index(from_):]:
            rep.emit(id_, lbl, "skipped", f"not run: {stopped_by} failed")

    try:
        # 1. migrate
        if not o.migrate:
            step("migrate", "skipped", "disabled")
        else:
            parts: list[str] = []
            states: list[str] = []
            # State is copied BEFORE the uninstall: `claude plugin uninstall` deletes the plugin data dir.
            dirs = plugin_data_dir(ctx.paths.claude_dir)
            if dirs:
                if dry:
                    parts.append(f"would copy state from {len(dirs)} plugin data dir(s)")
                else:
                    copied: list[str] = []
                    try:
                        for d in dirs:
                            copied.extend(migrate_plugin_state(d, ctx.paths.data_dir)["copied"])
                        if copied:
                            parts.append(f"copied {', '.join(dict.fromkeys(copied))}")
                    except Exception as err:  # noqa: BLE001
                        states.append("warning")
                        parts.append(f"state copy failed: {error_message(err)}")
            det = detect_odd_plugin(o.runner, ctx.env)
            if not det["ok"]:
                parts.append(f"plugin detection unavailable ({det['error']})")
            elif det["ids"]:
                if dry:
                    parts.append(f"would uninstall plugin {', '.join(det['ids'])}")
                else:
                    m = migrate_from_plugin(o.runner, det["ids"], ctx.env)
                    if m["failed"]:
                        states.append("warning")
                        parts.append(f"could not uninstall {', '.join(f'{f['id']} ({f['error']})' for f in m['failed'])}; remove it manually to avoid duplicate hooks")
                    else:
                        parts.append(f"uninstalled plugin {', '.join(m['uninstalled'])}")
                    if m["marketplace"] == "failed":
                        states.append("warning")
                        parts.append(f"marketplace not removed: {m['marketplaceError']}")
            status = _worst(states) if states else "ok" if any(p.startswith(("would", "uninstalled", "copied")) for p in parts) else "skipped"
            step("migrate", status, "; ".join(parts) if parts else "no plugin install found")

        # 2. payload source
        try:
            src = _resolve_source(o, ctx, dry, work)
        except Exception as err:  # noqa: BLE001
            step("source", "failed", error_message(err))
            stopped_by = "source"
            skip_rest("install")
            return FullResult(ok=False, dry_run=dry, version=version, steps=steps)
        version = src.version
        step("source", "ok", src.detail)

        # 3. files, models, manifest
        selection = o.selection or read_selection(ctx.paths.data_dir)
        if dry:
            if src.root:
                try:
                    plan = install_plan(InstallOptions(ctx.paths, src.root, src.version, selection))
                    summary = "; ".join(summarize_plan(plan).split("\n"))
                    warn = bool(plan.warnings) or any(a["action"] == "conflict" for a in plan.actions)
                    step("install", "warning" if warn else "ok", f"would install v{src.version} ({selection['profile']}): {summary}")
                except Exception as err:  # noqa: BLE001
                    step("install", "failed", error_message(err))
                    stopped_by = "install"
            else:
                step("install", "ok", f"would stage v{src.version} ({selection['profile']}) and install its files")
        else:
            try:
                r = run_install(InstallOptions(ctx.paths, src.root, src.version, selection, src.venv))  # type: ignore[arg-type]
                notes = [*(f"kept {c}" for c in r.conflicts), *r.warnings]
                step("install", "warning" if notes else "ok", f"v{r.version} ({selection['profile']}): {len(r.written)} files written{'; ' + '; '.join(notes) if notes else ''}")
            except Exception as err:  # noqa: BLE001
                step("install", "failed", error_message(err))
                stopped_by = "install"
        if stopped_by:
            skip_rest("hooks")
            return FullResult(ok=False, dry_run=dry, version=version, steps=steps, plan=plan)

        # 4. hooks
        if dry:
            n = len(build_hook_entries(src.root, ctx.paths.odd_home, ctx.default_odd_home)) if src.root and os.path.exists(os.path.join(src.root, "hooks", "hooks.json")) else None
            step("hooks", "ok", "would merge odd hooks into settings.json" if n is None else f"would merge hooks for {n} events into settings.json")
        else:
            try:
                r = install_hooks(_hooks_opts(ctx))
                step("hooks", "failed" if r.status == "error" else "ok", (r.error or "hooks failed") if r.status == "error" else "hooks already registered" if r.status == "unchanged" else "hooks registered")
            except Exception as err:  # noqa: BLE001
                step("hooks", "failed", error_message(err))

        # 5. output style
        if dry:
            step("output-style", "ok", 'would set outputStyle to "odd" (previous value is restored on uninstall)')
        else:
            try:
                r = install_output_style(ctx.managed)
                step("output-style", "failed" if r.status == "error" else "ok", (r.error or "output style failed") if r.status == "error" else 'outputStyle already "odd"' if r.status == "unchanged" else 'outputStyle set to "odd"')
            except Exception as err:  # noqa: BLE001
                step("output-style", "failed", error_message(err))

        # 6. MCP
        try:
            if dry:
                p = plan_mcp(o.runner, ctx.odd_root, ctx.env, ctx.managed.state_path)
                add = [s["name"] + (" (rewrite)" if s["action"] == "rewrite" else "") for s in p["servers"] if s["action"] in ("add", "rewrite")]
                unknown = [s for s in p["servers"] if s["action"] == "unknown"]
                step("mcp", "warning" if unknown else "ok", f"would register {', '.join(add) or 'nothing'}{'; ' + unknown[0]['detail'] if unknown else ''}")
            else:
                results = apply_mcp(o.runner, ctx.odd_root, ctx.managed.state_path, ctx.env, ctx.paths.data_dir)["results"]
                bad = [r for r in results if r["status"] in ("failed", "unknown")]
                step("mcp", "warning" if bad else "ok", ", ".join(f"{r['name']}: {r['status']}{' (' + r['detail'] + ')' if r['status'] in ('failed', 'unknown') else ''}" for r in results))
        except Exception as err:  # noqa: BLE001
            step("mcp", "failed", error_message(err))

        # 7. extras
        try:
            if dry:
                p = plan_extras(ctx.odd_root, extras, o.runner, ctx.env)
                step("extras", "warning" if p.warnings else "ok", f"would change {len(p.changes)} settings{'; ' + '; '.join(p.warnings) if p.warnings else ''}")
            else:
                r = apply_extras(ctx.managed, ctx.odd_root, extras, o.runner, ctx.env)
                if r.settings is not None and r.settings.status == "error":
                    step("extras", "failed", r.settings.error or "settings write failed")
                else:
                    _save_extras(ctx.managed.state_path, extras)
                    step("extras", "warning" if r.warnings else "ok", f"{len(r.settings.changed) if r.settings else 0} settings changed{'; ' + '; '.join(r.warnings) if r.warnings else ''}")
        except Exception as err:  # noqa: BLE001
            step("extras", "failed", error_message(err))

        # 8. dependencies
        if not o.deps:
            step("deps", "skipped", "disabled (--no-deps)")
        else:
            try:
                if dry:
                    acts = plan_deps(detect_deps(o.runner, ctx.env))
                    step("deps", "warning" if any(a["status"] == "manual" for a in acts) else "ok", ", ".join(f"{a['name']}: {'would install' if a['status'] == 'install' else a['status']}" for a in acts))
                else:
                    rs = install_deps(o.runner, o.confirm_dep or (lambda _a: False), ctx.env)
                    bad = any(r["status"] in ("failed", "manual") for r in rs)
                    all_idle = all(r["status"] in ("declined", "skipped") for r in rs) and any(r["status"] == "declined" for r in rs)
                    step("deps", "warning" if bad else "skipped" if all_idle else "ok", ", ".join(f"{r['name']}: {r['status']}{' (' + r['detail'] + ')' if r['status'] in ('failed', 'manual') else ''}" for r in rs))
            except Exception as err:  # noqa: BLE001
                step("deps", "failed", error_message(err))
        return FullResult(ok=not any(s.status == "failed" for s in steps), dry_run=dry, version=version, steps=steps, plan=plan, summary=summarize_plan(plan) if plan else None)
    finally:
        if work.get("dir"):
            shutil.rmtree(work["dir"], ignore_errors=True)


def plan_full_install(o: InstallFlowOptions) -> FullResult:
    """Dry run: the steps that would run and the file-level plan. Writes nothing."""
    return run_full_install(dataclasses.replace(o, dry_run=True))


# ---------------------------------------------------------------- uninstall


@dataclass(kw_only=True)
class UninstallFlowOptions(BaseOptions):
    purge: bool = False


UNINSTALL_STEPS = {
    "extras": "Restore status line, claude.ai sync, builtin plugins",
    "mcp": "Remove MCP servers odd-claude added",
    "output-style": "Restore the previous output style",
    "hooks": "Remove odd hooks from settings.json",
    "files": "Remove installed files",
}


def run_full_uninstall(o: UninstallFlowOptions, on_step: OnStep | None = None) -> FullResult:
    """Reverse of the install order. Never uninstalls Engram or codegraph."""
    ctx = flow_context(o.env, o.homedir)
    dry = o.dry_run
    rep = _Reporter(on_step)

    def guard(id_: str, fn: Callable[[], tuple[str, str]]) -> None:
        try:
            s, d = fn()
            rep.emit(id_, UNINSTALL_STEPS[id_], s, d)
        except Exception as err:  # noqa: BLE001
            rep.emit(id_, UNINSTALL_STEPS[id_], "failed", error_message(err))

    def restore_note(r: Any) -> tuple[str, str]:
        if r.status == "error":
            return "failed", r.error or "settings write failed"
        return ("warning" if r.kept else "ok"), f"{len(r.restored)} restored{'; ' + '; '.join(k['reason'] for k in r.kept) if r.kept else ''}"

    state = read_odd_state(ctx.managed.state_path)

    def extras_step() -> tuple[str, str]:
        if dry:
            owned = state.get("settings")
            n = sum(1 for s in (owned.values() if isinstance(owned, dict) else []) if s["path"][0] in OWNED_ROOTS)
            return "ok", f"would restore {n} settings"
        r = restore_note(remove_extras(ctx.managed))
        if "extras" in state:
            cur = read_odd_state(ctx.managed.state_path)
            cur.pop("extras", None)
            write_odd_state(ctx.managed.state_path, cur)
        return r

    def mcp_step() -> tuple[str, str]:
        mcp = state.get("mcp")
        recorded = mcp["added"] if isinstance(mcp, dict) and isinstance(mcp.get("added"), list) else []
        if dry:
            return "ok", f"would remove {', '.join(recorded)}" if recorded else "no servers recorded"
        results = remove_mcp(o.runner, ctx.managed.state_path, ctx.env)["results"]
        return ("warning" if any(r["status"] == "failed" for r in results) else "ok"), (
            ", ".join(f"{r['name']}: {r['status']}{' (' + r['detail'] + ')' if r['status'] == 'failed' else ''}" for r in results) if results else "no servers recorded"
        )

    def hooks_step() -> tuple[str, str]:
        if dry:
            return "ok", "would remove odd hook entries (foreign hooks stay)"
        r = uninstall_hooks(_hooks_opts(ctx, home=False))
        return ("failed" if r.status == "error" else "ok"), (r.error or "hooks failed") if r.status == "error" else "no odd hooks found" if r.status == "unchanged" else "odd hooks removed"

    holder: dict[str, Any] = {}

    def files_step() -> tuple[str, str]:
        plan = holder["plan"] = uninstall_plan(ctx.paths, o.purge)
        if dry:
            n = sum(1 for a in plan.actions if a["area"] == "file" and a["action"] == "remove")
            return "ok", f"would remove {n} files{' and purge data and backups' if o.purge else '; data and backups are kept'}"
        r = run_uninstall(ctx.paths, o.purge)
        if o.purge:
            try:
                os.unlink(ctx.managed.state_path)
            except FileNotFoundError:
                pass
            shutil.rmtree(os.path.join(ctx.paths.odd_home, "bin"), ignore_errors=True)
            try:
                os.rmdir(ctx.paths.odd_home)
            except OSError:
                pass  # not empty: leave it
        return ("warning" if r.kept else "ok"), f"{len(r.removed)} files removed{'; kept edited files: ' + ', '.join(r.kept) if r.kept else ''}{'; data and backups purged' if o.purge else ''}"

    guard("extras", extras_step)
    guard("mcp", mcp_step)
    guard("output-style", lambda: ("ok", "would restore the previous outputStyle") if dry else restore_note(uninstall_output_style(ctx.managed)))
    guard("hooks", hooks_step)
    guard("files", files_step)
    plan = holder.get("plan")
    return FullResult(ok=not any(s.status == "failed" for s in rep.steps), dry_run=dry, steps=rep.steps, summary=summarize_plan(plan) if plan else None)


# ---------------------------------------------------------------- update, rollback, models, backups


@dataclass(kw_only=True)
class UpdateFlowOptions(BaseOptions):
    force: bool = False
    #: Overrides the stored selection (default: the installed one).
    selection: ModelSelection | None = None
    now: Callable[[], float] | None = None
    #: Re-apply with the freshly staged version's installer (a child process through the runner) instead of the running code.
    reapply_in_new_version: bool = False


@dataclass(kw_only=True)
class UpdateFlowResult(FullResult):
    status: str = ""
    from_: str | None = None
    to: str | None = None


def run_update_flow(o: UpdateFlowOptions, on_step: OnStep | None = None) -> UpdateFlowResult:
    """run_update, then re-applies hooks, MCP and extras idempotently with the options saved at install."""
    if o.dry_run:
        return _update_flow(o, on_step)
    ctx = flow_context(o.env, o.homedir)
    release = _acquire_lock(ctx.paths.odd_home)
    if isinstance(release, str):
        rep = _Reporter(on_step)
        rep.emit("lock", "Update lock", "failed", release)
        return UpdateFlowResult(ok=False, steps=rep.steps, status="failed", from_=active_version(ctx.paths))
    try:
        return _update_flow(o, on_step)
    finally:
        release()


def _update_flow(o: UpdateFlowOptions, on_step: OnStep | None) -> UpdateFlowResult:
    ctx = flow_context(o.env, o.homedir)
    rep = _Reporter(on_step)
    selection = o.selection or read_selection(ctx.paths.data_dir)
    lbl = "Update from GitHub Releases"
    try:
        u: UpdateResult = run_update(o.runner, o.env, ctx.paths, selection, o.force, o.dry_run, o.now)
    except Exception as err:  # noqa: BLE001
        rep.emit("update", lbl, "failed", error_message(err))
        return UpdateFlowResult(ok=False, dry_run=o.dry_run, steps=rep.steps, status="failed", from_=active_version(ctx.paths))
    base: dict[str, Any] = {"dry_run": o.dry_run, "version": u.to or u.from_, "status": u.status, "from_": u.from_, "to": u.to}
    if u.status in ("check-failed", "failed"):
        rep.emit("update", lbl, "failed", f"{u.error or 'update failed'}{'; previous version restored' if u.rolled_back else ''}")
        return UpdateFlowResult(ok=False, steps=rep.steps, **base)
    if u.status == "up-to-date":
        rep.emit("update", lbl, "skipped", f"already on v{u.from_}")
        return UpdateFlowResult(ok=True, steps=rep.steps, **base)
    if u.status == "dry-run":
        rep.emit("update", lbl, "ok", f"would update {u.from_ or 'none'} -> {u.to}: {'; '.join(u.steps or [])}")
        return UpdateFlowResult(ok=True, steps=rep.steps, **base)
    rep.emit("update", lbl, "warning" if u.warnings else "ok", f"{u.from_ or 'none'} -> {u.to}")
    reapply: list[StepResult] | None = None
    if o.reapply_in_new_version and u.to is not None:
        via = _reapply_with_new_installer(o, ctx, u.to)
        if "timed_out" in via:
            rep.emit("reapply", "Re-apply with the new installer", "failed", via["timed_out"])
            return UpdateFlowResult(ok=False, steps=rep.steps, **base)
        if "steps" in via:
            reapply = [rep.emit(s.id, s.label, s.status, s.detail) for s in via["steps"]]
        else:
            rep.emit("reapply", "Re-apply with the new installer", "warning", f"{via['reason']}; re-applied with the running version")
    if reapply is None:
        reapply = _reapply_integrations(o, ctx, rep)
    return UpdateFlowResult(ok=not any(s.status == "failed" for s in reapply), steps=rep.steps, **base)


REAPPLY_TIMEOUT_S = 300
_STATUSES = ("ok", "skipped", "warning", "failed")


def _reapply_with_new_installer(o: BaseOptions, ctx: FlowContext, to: str) -> dict[str, Any]:
    """Runs `reapply --json` with the staged version's own venv python, so a release that adds migrations applies them in the same `update`.
    Anything but a parseable step list (spawn error, old installer without the command) falls back. The runner must accept `timeout`."""
    py = os.path.join(ctx.paths.versions_dir, to, "venv", "bin", "python")
    # The child is the new version's own interpreter: nothing of this process's import path may leak into it.
    env = {k: v for k, v in o.env.items() if v is not None and k not in ("PYTHONPATH", "PYTHONHOME")}
    env["HOME"] = o.homedir
    try:
        r: RunResult = o.runner(py, ["-m", "odd_claude.installer", "reapply", "--json"], env=env, timeout=REAPPLY_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # A child killed mid-run may have half-applied a migration: never repeat it in-process on top of that.
        return {"timed_out": f"the v{to} installer timed out after {REAPPLY_TIMEOUT_S} s; run update again"}
    except Exception as err:  # noqa: BLE001
        return {"reason": f"could not start the v{to} installer ({error_message(err)})"}
    try:
        doc = json.loads(r.stdout)
        raw = doc.get("steps") if isinstance(doc, dict) else None
        if isinstance(raw, list) and raw and all(isinstance(x, dict) and isinstance(x.get("id"), str) and isinstance(x.get("label"), str) and x.get("status") in _STATUSES for x in raw):
            return {"steps": [StepResult(x["id"], x["label"], x["status"], x["detail"] if isinstance(x.get("detail"), str) else "") for x in raw]}
    except ValueError:
        pass  # not JSON
    return {"reason": f"the v{to} installer has no usable reapply (exit {'null' if r.code is None else r.code}: {_first_line(r.stderr) or 'no output'})"}


def run_reapply(o: BaseOptions, on_step: OnStep | None = None) -> FullResult:
    """Internal `reapply`: hooks, MCP and extras for the installed version, with the options saved at install."""
    ctx = flow_context(o.env, o.homedir)
    rep = _Reporter(on_step)
    version = active_version(ctx.paths)
    if version is None:
        rep.emit("reapply", "Re-apply integrations", "failed", "odd-claude is not installed; run install first")
        return FullResult(ok=False, dry_run=o.dry_run, version=version, steps=rep.steps)
    out = [rep.emit("reapply", "Re-apply integrations", "ok", "would refresh hooks, MCP and extras")] if o.dry_run else _reapply_integrations(o, ctx, rep)
    return FullResult(ok=not any(s.status == "failed" for s in out), dry_run=o.dry_run, version=version, steps=rep.steps)


def _integration_steps(o: BaseOptions, ctx: FlowContext, rep: _Reporter, shape: str = "v10", extras: bool = True) -> list[StepResult]:
    out: list[StepResult] = []

    def add(id_: str, status: str, detail: str) -> None:
        out.append(rep.emit(id_, _LABELS[id_], status, detail))

    try:
        h = install_hooks(_hooks_opts(ctx, shape=shape))
        add("hooks", "failed" if h.status == "error" else "ok", (h.error or "hooks failed") if h.status == "error" else "hooks refreshed")
    except Exception as err:  # noqa: BLE001
        add("hooks", "failed", error_message(err))
    try:
        results = apply_mcp(o.runner, ctx.odd_root, ctx.managed.state_path, ctx.env, ctx.paths.data_dir, shape)["results"]
        add("mcp", "warning" if any(r["status"] in ("failed", "unknown") for r in results) else "ok", ", ".join(f"{r['name']}: {r['status']}" for r in results))
    except Exception as err:  # noqa: BLE001
        add("mcp", "failed", error_message(err))
    if extras:
        retire_deny_profile(ctx, rep, out)
        try:
            r = apply_extras(ctx.managed, ctx.odd_root, _saved_extras(ctx.managed.state_path), o.runner, ctx.env)
            failed = r.settings is not None and r.settings.status == "error"
            add("extras", "failed" if failed else "warning" if r.warnings else "ok", (r.settings.error or "settings write failed") if failed else f"{len(r.settings.changed) if r.settings else 0} settings changed")
        except Exception as err:  # noqa: BLE001
            add("extras", "failed", error_message(err))
    return out


def retire_deny_profile(ctx: FlowContext, rep: _Reporter, out: list[StepResult]) -> None:
    """S6g: the opt-in deny profile is retired (the PreToolUse guards replace it). Removes the rules the state records odd-claude wrote; a rule
    the user had before, or added by hand, is never recorded and survives. Silent when nothing was recorded; a failure is a warning."""
    try:
        opts = SetupOptions(ctx.managed.settings_path, ctx.paths.data_dir)
        if not read_deny_owned(opts.data_dir):
            return
        r = apply_deny_profile(opts, "remove")
        status, detail = ("warning", f"could not remove the retired deny profile rules: {r.error}") if r.status == "error" else ("ok", "removed the retired deny profile rules odd-claude wrote")
    except Exception as err:  # noqa: BLE001
        status, detail = "warning", f"could not remove the retired deny profile rules: {error_message(err)}"
    out.append(rep.emit("deny-profile", "Retire deny profile", status, detail))


def _reapply_integrations(o: BaseOptions, ctx: FlowContext, rep: _Reporter) -> list[StepResult]:
    return _integration_steps(o, ctx, rep)


@dataclass(kw_only=True)
class RollbackFlowResult(FullResult):
    rollback: RollbackResult | None = None


def layout_shape(paths: InstallPaths, version: str) -> str:
    """"v9" for a staged version with the node layout (`dist/hooks/run.js`, no venv), else "v10"."""
    d = os.path.join(paths.versions_dir, version)
    return "v9" if not venv_ready(d) and os.path.exists(os.path.join(d, "dist", "hooks", "run.js")) else "v10"


def run_rollback(o: BaseOptions, to: str | None = None, selection: ModelSelection | None = None, on_step: OnStep | None = None) -> RollbackFlowResult:
    """T3's `rollback` (never a restage: a v9 version dir keeps its dist/), then hooks and the odd-review MCP registration are rewritten to the shape
    of the target's layout, so a rollback to v9 leaves a working v9."""
    ctx = flow_context(o.env, o.homedir)
    rep = _Reporter(on_step)
    r = rollback(ctx.paths, selection or read_selection(ctx.paths.data_dir), to)
    lbl = "Roll back to the previous version"
    if not r.ok:
        rep.emit("rollback", lbl, "failed", r.error or "rollback failed")
        return RollbackFlowResult(ok=False, version=r.to or r.from_, steps=rep.steps, rollback=r)
    rep.emit("rollback", lbl, "warning" if r.warnings else "ok", f"{r.from_ or 'none'} -> {r.to}")
    out = _integration_steps(o, ctx, rep, layout_shape(ctx.paths, r.to), extras=False)  # type: ignore[arg-type]
    return RollbackFlowResult(ok=not any(s.status == "failed" for s in out), version=r.to, steps=rep.steps, rollback=r)


def apply_models(env: Env, homedir: str, selection: ModelSelection, on_step: OnStep | None = None) -> FullResult:
    """"Configure models": re-installs agent files and profile state for the installed version from its staged payload."""
    ctx = flow_context(env, homedir)
    rep = _Reporter(on_step)
    lbl = "Apply the model selection"
    version = active_version(ctx.paths)
    if version is None:
        rep.emit("models", lbl, "failed", "odd-claude is not installed; run install first")
        return FullResult(ok=False, version=version, steps=rep.steps)
    try:
        r = run_install(InstallOptions(ctx.paths, os.path.join(ctx.paths.versions_dir, version), version, selection))
        rep.emit("models", lbl, "warning" if r.conflicts else "ok", f"{selection['profile']}: {len(r.written)} agent/skill files updated{'; kept edited files: ' + ', '.join(r.conflicts) if r.conflicts else ''}")
        return FullResult(ok=True, version=version, steps=rep.steps)
    except Exception as err:  # noqa: BLE001
        rep.emit("models", lbl, "failed", error_message(err))
        return FullResult(ok=False, version=version, steps=rep.steps)


def backups_of(env: Env, homedir: str) -> list[BackupInfo]:
    return list_backups(flow_context(env, homedir).paths)


def restore_backup_flow(env: Env, homedir: str, id_: str, on_step: OnStep | None = None) -> FullResult:
    rep = _Reporter(on_step)
    try:
        files = restore_backup(flow_context(env, homedir).paths, id_)
        rep.emit("restore", "Restore backup", "ok", f"{len(files)} files restored from {id_}")
        return FullResult(ok=True, steps=rep.steps)
    except Exception as err:  # noqa: BLE001
        rep.emit("restore", "Restore backup", "failed", error_message(err))
        return FullResult(ok=False, steps=rep.steps)
