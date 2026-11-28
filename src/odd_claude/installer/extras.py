"""Optional settings.json extras: status line, claude.ai sync switches, builtin plugin disabling (port of v9 installer/extras.ts).
Everything goes through apply_managed_settings / restore_managed_settings, so previous values are recorded and uninstall restores exactly these paths
(absent keys are removed again)."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .builtin_plugins import BuiltinSelection, builtin_plugin_changes, discover_builtin_plugins
from .claude_ai import CLAUDE_AI_DEFAULTS, ClaudeAiOptions, claude_ai_changes
from .managed_settings import (
    ApplyManagedResult, ManagedPaths, RestoreManagedResult, SettingsChange, apply_managed_settings, read_odd_state, restore_managed_settings, key_of,
)
from .mcp import McpRunner, default_runner
from .statusline import STATUSLINE_PATH, statusline_changes


@dataclass
class ExtrasOptions:
    status_line: bool = True
    claude_ai: ClaudeAiOptions = field(default_factory=lambda: dict(CLAUDE_AI_DEFAULTS))
    builtin: BuiltinSelection = field(default_factory=lambda: {"mode": "all"})


DEFAULT_EXTRAS = ExtrasOptions()


@dataclass
class ExtrasPlan:
    changes: list[SettingsChange] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Discovery result; None when the builtin step is "keep" (discovery is not run).
    builtin: dict[str, Any] | None = None


@dataclass
class ExtrasApplyResult(ExtrasPlan):
    settings: ApplyManagedResult | None = None


def plan_extras(odd_root: str, options: ExtrasOptions, runner: McpRunner | None = None, env: Mapping[str, str] | None = None) -> ExtrasPlan:
    plan = ExtrasPlan()
    if options.status_line:
        plan.changes.extend(statusline_changes(odd_root))
    plan.changes.extend(claude_ai_changes(options.claude_ai))
    if options.builtin["mode"] != "keep":
        plan.builtin = discover_builtin_plugins(runner or default_runner, env)
        if not plan.builtin["ok"]:
            plan.warnings.append(f"builtin plugins skipped: {plan.builtin['error']}")
        else:
            b = builtin_plugin_changes(plan.builtin["plugins"], options.builtin)
            plan.changes.extend(b.changes)
            if b.unknown:
                plan.warnings.append(f"unknown builtin plugin ids ignored: {', '.join(b.unknown)}")
            if b.protected_skipped:
                plan.warnings.append(f"protected builtin plugin ids left untouched: {', '.join(b.protected_skipped)}")
    return plan


OWNED_ROOTS = {STATUSLINE_PATH[0], "disableClaudeAiConnectors", "syncClaudeAiSkills", "syncClaudeAiPlugins", "enabledPlugins"}


def _owned_paths(paths: ManagedPaths) -> list[list[str]]:
    settings = read_odd_state(paths.state_path).get("settings")
    return [o["path"] for o in (settings.values() if isinstance(settings, dict) else [])]


def apply_extras(paths: ManagedPaths, odd_root: str, options: ExtrasOptions, runner: McpRunner | None = None, env: Mapping[str, str] | None = None) -> ExtrasApplyResult:
    plan = plan_extras(odd_root, options, runner, env)
    out = ExtrasApplyResult(plan.changes, plan.warnings, plan.builtin)
    # Owned keys an option now turns off go back to their previous value. enabledPlugins only when builtin is "keep" or
    # discovery succeeded: a failed discovery also yields no changes and must not undo them.
    wanted = {key_of(c["path"]) for c in plan.changes}
    discovered = options.builtin["mode"] == "keep" or (plan.builtin is not None and plan.builtin["ok"] is True)
    stale = [p for p in _owned_paths(paths) if p[0] in OWNED_ROOTS and (p[0] != "enabledPlugins" or discovered) and key_of(p) not in wanted]
    restored = restore_managed_settings(paths, stale)
    if restored.status == "error":
        out.settings = ApplyManagedResult("error", restored.backup_path, restored.error)
        return out
    if not plan.changes:
        if restored.status == "applied":
            out.settings = ApplyManagedResult(restored.status, restored.backup_path, restored.error, restored.restored)
        return out
    out.settings = apply_managed_settings(paths, plan.changes)
    return out


def remove_extras(paths: ManagedPaths) -> RestoreManagedResult:
    """Restores every path owned by the extras (never outputStyle or hook paths)."""
    return restore_managed_settings(paths, [p for p in _owned_paths(paths) if p[0] in OWNED_ROOTS])
