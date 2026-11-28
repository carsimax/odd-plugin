"""`odd-claude [command] [flags]`: the non-interactive front end over the orchestrator (port of v9 installer/cli.ts). The TUI is injected (`start_tui`) so this
module stays free of UI code (Phase 7)."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..lib.js import js_stringify
from ..lib.setup_fs import error_message
from .args import ParsedArgs, extras_from_args, parse_args, selection_from_args, usage
from .mcp import McpRunner
from .orchestrate import (
    BaseOptions, FullResult, InstallFlowOptions, StepResult, UninstallFlowOptions, UpdateFlowOptions, apply_models, backups_of, detect, restore_backup_flow, run_full_install,
    run_full_uninstall, run_reapply, run_rollback, run_update_flow,
)


@dataclass
class CliIo:
    env: Mapping[str, str | None]
    homedir: str
    runner: McpRunner
    stdout: Callable[[str], Any]
    stderr: Callable[[str], Any]
    #: stdin and stdout are both terminals.
    is_tty: bool
    version: str
    start_tui: Callable[[ParsedArgs, "CliIo"], int] | None = None


_MARK = {"ok": "[ok]", "skipped": "[skip]", "warning": "[warn]", "failed": "[FAIL]"}


def format_step(s: StepResult) -> str:
    return f"{_MARK[s.status]} {s.label}{': ' + s.detail if s.detail else ''}"


def run_cli(argv: list[str], io: CliIo) -> int:
    parsed = parse_args(argv)
    if not parsed.ok:
        io.stderr(f"odd-claude: {parsed.error}\n\n{usage()}")
        return 2
    a = parsed.args
    assert a is not None
    if a.help:
        io.stdout(usage())
        return 0
    if a.version:
        io.stdout(f"{io.version}\n")
        return 0
    if a.command is None:
        if io.is_tty and io.start_tui:
            return io.start_tui(a, io)
        io.stderr(usage())
        return 2
    try:
        selection = selection_from_args(a)
    except ValueError as err:
        io.stderr(f"odd-claude: {error_message(err)}\n")
        return 2
    try:
        return _dispatch(a, selection, io)
    except Exception as err:  # noqa: BLE001
        io.stderr(f"odd-claude: {error_message(err)}\n")
        return 1


def _finish(command: str, r: FullResult, a: ParsedArgs, io: CliIo) -> int:
    if a.json:
        doc: dict[str, Any] = {"ok": r.ok, "command": command, "dryRun": r.dry_run, "version": r.version, "steps": [s.to_json() for s in r.steps]}
        if r.summary:
            doc["summary"] = r.summary
        io.stdout(js_stringify(doc, 2) + "\n")
    return 0 if r.ok else 1


def _dispatch(a: ParsedArgs, selection: Any, io: CliIo) -> int:
    base = {"env": io.env, "homedir": io.homedir, "runner": io.runner, "dry_run": a.dry_run}

    def show(s: StepResult) -> None:
        if not a.json:
            io.stdout(f"{format_step(s)}\n")

    cmd = a.command
    if cmd == "install":
        r = run_full_install(InstallFlowOptions(**base, source=a.source, selection=selection, extras=extras_from_args(a), deps=a.deps, confirm_dep=lambda _a: a.yes, force=a.force), show)
        if not a.json and r.summary:
            io.stdout(f"\n{r.summary}\n")
        return _finish("install", r, a, io)
    if cmd == "update":
        return _finish("update", run_update_flow(UpdateFlowOptions(**base, force=a.force, selection=selection, reapply_in_new_version=True), show), a, io)
    if cmd == "reapply":
        return _finish("reapply", run_reapply(BaseOptions(**base), show), a, io)
    if cmd == "uninstall":
        return _finish("uninstall", run_full_uninstall(UninstallFlowOptions(**base, purge=a.purge), show), a, io)
    if cmd == "rollback":
        return _finish("rollback", run_rollback(BaseOptions(**base), a.to, selection, show), a, io)
    if cmd == "models":
        if not selection:
            io.stderr("odd-claude: models needs --profile or --model\n")
            return 2
        return _finish("models", apply_models(io.env, io.homedir, selection, show), a, io)
    if cmd == "backups":
        if a.restore is not None:
            return _finish("backups", restore_backup_flow(io.env, io.homedir, a.restore, show), a, io)
        backups = backups_of(io.env, io.homedir)
        if a.json:
            io.stdout(js_stringify({"ok": True, "command": "backups", "backups": [{"id": b.id, "files": b.files} for b in backups]}, 2) + "\n")
        else:
            io.stdout("no backups\n" if not backups else "\n".join(f"{b.id}  {len(b.files)} files" for b in backups) + "\n")
        return 0
    # status
    d = detect(io.env, io.homedir, io.runner)
    if a.json:
        io.stdout(js_stringify({"ok": True, "command": "status", **d.to_json()}, 2) + "\n")
    else:
        uv = d.uv["version"] if d.uv.get("version") else "found"
        gh = "authenticated" if d.gh["authenticated"] else "not authenticated"
        io.stdout("\n".join([
            f"odd-claude: {'v' + d.installed_version if d.installed_version else 'not installed'}{' (update available: v' + d.update_available + ')' if d.update_available else ''}",
            f"uv: {uv if d.uv['present'] else 'not found (needed to install and update)'}",
            f"claude: {(d.claude.get('version') or 'found') if d.claude['present'] else 'not found'}",
            f"gh: {gh if d.gh['present'] else 'not found'}",
            f"engram: {'found' if d.deps['engram'] else 'missing'}, codegraph: {'found' if d.deps['codegraph'] else 'missing'}",
            f"profile: {d.selection['profile']}",
            f"plugin install found: {', '.join(d.plugin_ids)} (install migrates it)" if d.plugin_ids else "no plugin install found",
        ]) + "\n")
    return 0
