"""Install/uninstall as a serializable list of actions (for --dry-run, nothing is written) plus the runners that execute them (port of v9 installer/plan.ts).
PlanAction is a JSON-shaped dict `{area, action, path, detail?}`."""
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from .files import (
    FilePlan, InstallResult, UninstallFilesPlan, UninstallResult, apply_install_files, apply_uninstall_files, plan_install_files, plan_uninstall_files,
)
from .manifest import ModelSelection
from .models import read_selection, write_profile_state
from .payload import VenvSpec, active_version, payload_would_change, stage_payload
from .paths import InstallPaths

PlanAction = dict[str, str]


@dataclass
class InstallPlan:
    version: str
    actions: list[PlanAction]
    warnings: list[str]
    #: Internal plan with file contents; not part of the serializable `actions`.
    files: FilePlan


@dataclass
class UninstallPlan:
    actions: list[PlanAction]
    files: UninstallFilesPlan


@dataclass
class InstallOptions:
    paths: InstallPaths
    #: Release payload root (`<repo>/payload`, or an extracted release bundle).
    source_root: str
    version: str
    selection: ModelSelection
    #: When set, the staged version also gets its venv (uv venv + wheel install).
    venv: VenvSpec | None = None


def _profiles_file(paths: InstallPaths) -> str:
    return os.path.join(paths.data_dir, "profiles.json")


def _profile_unchanged(paths: InstallPaths, selection: ModelSelection) -> bool:
    if not os.path.exists(_profiles_file(paths)):
        return False
    cur = read_selection(paths.data_dir)
    return cur["profile"] == selection["profile"] and all(cur["roles"].get(r) == m for r, m in selection["roles"].items())


def _act(area: str, action: str, path: str, detail: str | None = None) -> PlanAction:
    return {"area": area, "action": action, "path": path, **({"detail": detail} if detail else {})}


def install_plan(opts: InstallOptions) -> InstallPlan:
    """Pure: reads the source and the current install, writes nothing."""
    paths, version, selection = opts.paths, opts.version, opts.selection
    files = plan_install_files(paths, selection, payload_dir=opts.source_root, odd_version=version)
    version_dir = os.path.join(paths.versions_dir, version)
    actions = [
        _act("payload", "create" if not os.path.exists(version_dir) else "update" if payload_would_change(opts.source_root, paths, version) else "unchanged", version_dir),
        _act("payload", "unchanged" if active_version(paths) == version else "update" if os.path.exists(paths.current_link) else "create", paths.current_link, f"-> versions/{version}"),
        *[_act("file", a.action, a.target, a.reason) for a in files.actions],
        *[_act("file", b["action"], f"{files.claude_md}#{b['id']}", b.get("reason")) for b in files.blocks],
        _act("profile", "unchanged" if _profile_unchanged(paths, selection) else "update" if os.path.exists(_profiles_file(paths)) else "create", _profiles_file(paths), selection["profile"]),
        _act("manifest", "update" if os.path.exists(paths.manifest_path) else "create", paths.manifest_path),
    ]
    return InstallPlan(version, actions, files.warnings, files)


def uninstall_plan(paths: InstallPaths, purge: bool = False) -> UninstallPlan:
    files = plan_uninstall_files(paths)
    actions = [
        *[
            _act("file", "remove" if a.action == "remove" else "keep", f"{a.target}{a.rel[len('CLAUDE.md'):]}" if a.rel.startswith("CLAUDE.md#") else a.target, a.reason)
            for a in files.actions
            if a.action != "missing"
        ],
        _act("payload", "remove", paths.current_link),
        _act("payload", "remove", paths.versions_dir),
        _act("manifest", "update" if any(a.action == "keep" for a in files.actions) else "remove", paths.manifest_path),
        _act("data", "remove" if purge else "keep", paths.data_dir),
        _act("data", "remove" if purge else "keep", paths.backups_dir),
    ]
    return UninstallPlan(actions, files)


def summarize_plan(plan: "Mapping[str, object] | InstallPlan | UninstallPlan") -> str:
    """One line per area and action with counts, then conflicts and warnings. Accepts a plan object or a `{actions, warnings}` mapping."""
    actions = plan["actions"] if isinstance(plan, Mapping) else plan.actions
    warnings = (plan.get("warnings") if isinstance(plan, Mapping) else getattr(plan, "warnings", None)) or []
    lines: list[str] = []
    for area in ("payload", "file", "profile", "manifest", "data"):
        counts: dict[str, int] = {}
        for a in (x for x in actions if x["area"] == area):
            counts[a["action"]] = counts.get(a["action"], 0) + 1
        if counts:
            lines.append(f"{area}: {', '.join(f'{n} {k}' for k, n in counts.items())}")
    lines.extend(f"conflict: {a['path']} ({a.get('detail') or 'kept'})" for a in actions if a["action"] == "conflict")
    lines.extend(f"warning: {w}" for w in warnings)
    return "\n".join(lines)


@dataclass
class RunInstallResult(InstallResult):
    version: str = ""
    payload_changed: bool = False
    warnings: list[str] = field(default_factory=list)


def run_install(opts: InstallOptions) -> RunInstallResult:
    """Stages the payload, persists the model profile, then installs the files and the ledger."""
    staged = stage_payload(opts.source_root, opts.paths, opts.version, opts.venv)
    write_profile_state(opts.paths.data_dir, opts.selection)
    plan = plan_install_files(opts.paths, opts.selection, odd_version=opts.version)
    r = apply_install_files(opts.paths, plan)
    return RunInstallResult(r.backup_dir, r.written, r.conflicts, r.removed, opts.version, staged.changed, plan.warnings)


def run_uninstall(paths: InstallPaths, purge: bool = False) -> UninstallResult:
    return apply_uninstall_files(paths, purge)
