"""What the TUI needs from the installer, behind one interface so tests drive the screens with fakes (port of tui/src/services.ts). Every method calls the Phase 6 functions
in `odd_claude.installer`; nothing is re-implemented and no CLI is spawned. The methods block, so the app runs them in worker threads."""
from dataclasses import dataclass

from ..installer.args import ParsedArgs
from ..installer.backup import BackupInfo, list_backups
from ..installer.builtin_plugins import discover_builtin_plugins
from ..installer.cli import CliIo
from ..installer.extras import ExtrasOptions
from ..installer.manifest import ModelSelection
from ..installer.orchestrate import (
    Detection, FullResult, InstallFlowOptions, OnStep, UninstallFlowOptions, UpdateFlowOptions, apply_models, detect, flow_context, plan_full_install,
    restore_backup_flow, run_full_install, run_full_uninstall, run_update_flow,
)


@dataclass
class RunRequest:
    flow: str
    selection: ModelSelection
    extras: ExtrasOptions
    #: Install the missing dependencies (the user confirmed on the Dependencies screen).
    deps: bool
    purge: bool
    backup_id: str | None = None


class Services:
    def __init__(self, io: CliIo, args: ParsedArgs) -> None:
        self.io, self.args = io, args

    def _base(self) -> dict:
        return {"env": self.io.env, "homedir": self.io.homedir, "runner": self.io.runner}

    def _install(self, req: RunRequest, **kw) -> InstallFlowOptions:
        return InstallFlowOptions(**self._base(), source=self.args.source, selection=req.selection, extras=req.extras, deps=req.deps, confirm_dep=lambda _a: req.deps, force=self.args.force, **kw)

    def detect(self) -> Detection:
        return detect(self.io.env, self.io.homedir, self.io.runner)

    def builtins(self) -> dict:
        return discover_builtin_plugins(self.io.runner, self.io.env)

    def plan(self, req: RunRequest) -> FullResult:
        """Dry run for the Review screen: nothing is written."""
        if req.flow == "install":
            return plan_full_install(self._install(req))
        return run_update_flow(UpdateFlowOptions(**self._base(), dry_run=True, force=self.args.force))

    def run(self, req: RunRequest, on_step: OnStep) -> FullResult:
        if req.flow == "install":
            return run_full_install(self._install(req), on_step)
        if req.flow == "update":
            return run_update_flow(UpdateFlowOptions(**self._base(), force=self.args.force, reapply_in_new_version=True), on_step)
        if req.flow == "models":
            return apply_models(self.io.env, self.io.homedir, req.selection, on_step)
        if req.flow == "uninstall":
            return run_full_uninstall(UninstallFlowOptions(**self._base(), purge=req.purge), on_step)
        return restore_backup_flow(self.io.env, self.io.homedir, req.backup_id or "", on_step)

    def backups(self) -> list[BackupInfo]:
        return list_backups(flow_context(self.io.env, self.io.homedir).paths)


def create_services(io: CliIo, args: ParsedArgs) -> Services:
    return Services(io, args)
