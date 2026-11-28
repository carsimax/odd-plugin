"""Builtin plugins (`<name>@builtin`) differ per account and Claude Code version, so they are discovered at install time with `claude plugin list --json`
(port of v9 installer/builtin-plugins.ts). Managed-scope entries and the security guard are protected."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..lib.js import js_json_loads, js_trim
from ..lib.setup_fs import error_message
from .managed_settings import SettingsChange
from .mcp import McpRunner, default_runner

#: `{"id", "scope", "enabled", "protected"}` (scope/enabled are None when claude did not report them)
BuiltinPlugin = dict[str, Any]
#: `{"mode": "all"}` | `{"mode": "keep"}` | `{"mode": "subset", "ids": [...]}`
BuiltinSelection = dict[str, Any]

SECURITY_GUARD_ID = "cc-plugin-sec-default@builtin"


@dataclass
class BuiltinChanges:
    changes: list[SettingsChange] = field(default_factory=list)
    #: Requested ids that are not discovered builtins.
    unknown: list[str] = field(default_factory=list)
    #: Requested ids that are protected and were left alone.
    protected_skipped: list[str] = field(default_factory=list)


def discover_builtin_plugins(runner: McpRunner = default_runner, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`{"ok": True, "plugins": [...]}` or `{"ok": False, "error": str}`."""
    try:
        r = runner("claude", ["plugin", "list", "--json"], env=env)
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "error": f"claude plugin list failed: {error_message(err)}"}
    if r.code != 0:
        return {"ok": False, "error": f"claude plugin list failed: {(js_trim(r.stderr) or js_trim(r.stdout) or f'exit {'null' if r.code is None else r.code}').split(chr(10))[0]}"}
    try:
        parsed = js_json_loads(r.stdout)
    except ValueError:
        return {"ok": False, "error": "claude plugin list --json did not return valid JSON"}
    if not isinstance(parsed, list):
        return {"ok": False, "error": "claude plugin list --json did not return a list"}
    plugins: list[BuiltinPlugin] = []
    for e in parsed:
        if not isinstance(e, dict):
            continue
        id_, scope, enabled = e.get("id"), e.get("scope"), e.get("enabled")
        if not isinstance(id_, str) or not id_.endswith("@builtin"):
            continue
        plugins.append({
            "id": id_,
            "scope": scope if isinstance(scope, str) else None,
            "enabled": enabled if isinstance(enabled, bool) else None,
            "protected": scope == "managed" or id_ == SECURITY_GUARD_ID,
        })
    return {"ok": True, "plugins": plugins}


def builtin_plugin_changes(discovered: list[BuiltinPlugin], selection: BuiltinSelection) -> BuiltinChanges:
    result = BuiltinChanges()
    if selection["mode"] == "keep":
        return result

    def disable(p: BuiltinPlugin) -> None:
        result.changes.append({"path": ["enabledPlugins", p["id"]], "value": False})

    if selection["mode"] == "all":
        for p in discovered:
            if not p["protected"]:
                disable(p)
        return result
    by_id = {p["id"]: p for p in discovered}
    for id_ in dict.fromkeys(selection["ids"]):
        p = by_id.get(id_)
        if p is None:
            result.unknown.append(id_)
        elif p["protected"]:
            result.protected_skipped.append(id_)
        else:
            disable(p)
    return result
