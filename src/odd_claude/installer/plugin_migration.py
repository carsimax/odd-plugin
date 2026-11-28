"""Migration from the Claude Code plugin install: detect it, uninstall it through the `claude` CLI (injected runner), and carry the persisted state files
over to the new data dir without overwriting anything already there (port of v9 installer/plugin-migration.ts)."""
import os
from collections.abc import Mapping
from typing import Any

from ..lib.js import js_json_loads, js_trim
from ..lib.setup_fs import error_message
from ..lib.state import atomic_write_file
from .mcp import McpRunner, RunResult

MARKETPLACE = "odd-claude"
STATE_FILES = ["profiles.json", "persona.json", "delegation.json", "background-subagents.json", "codegraph-trust.json"]


def _run(runner: McpRunner, args: list[str], env: Mapping[str, str | None] | None) -> RunResult:
    try:
        return runner("claude", args, env=env)
    except Exception as err:  # noqa: BLE001
        return RunResult(None, "", error_message(err))


def _first_line(r: RunResult) -> str:
    return (js_trim(r.stderr) or js_trim(r.stdout) or f"exit {'null' if r.code is None else r.code}").split("\n")[0]


def _entries(raw: str) -> list[dict[str, Any]] | None:
    try:
        v = js_json_loads(raw)
    except ValueError:
        return None
    if isinstance(v, dict):
        v = v.get("plugins") if v.get("plugins") is not None else v.get("marketplaces")
    return [e for e in v if isinstance(e, dict)] if isinstance(v, list) else None


def detect_odd_plugin(runner: McpRunner, env: Mapping[str, str | None] | None = None) -> dict[str, Any]:
    """`{"ok": True, "ids": [...]}` or `{"ok": False, "error": str}`."""
    r = _run(runner, ["plugin", "list", "--json"], env)
    if r.code != 0:
        return {"ok": False, "error": f"claude plugin list --json failed: {_first_line(r)}"}
    items = _entries(r.stdout)
    if items is None:
        return {"ok": False, "error": "claude plugin list --json returned output that is not a JSON list"}
    return {"ok": True, "ids": [e["id"] for e in items if isinstance(e.get("id"), str) and e["id"].startswith("odd-claude@")]}


def migrate_from_plugin(runner: McpRunner, ids: list[str], env: Mapping[str, str | None] | None = None) -> dict[str, Any]:
    """`{"uninstalled", "failed": [{id, error}], "marketplace": removed|absent|skipped|unsupported|failed, "marketplaceError"?}`."""
    uninstalled: list[str] = []
    failed: list[dict[str, str]] = []
    for id_ in ids:
        r = _run(runner, ["plugin", "uninstall", id_], env)
        if r.code == 0:
            uninstalled.append(id_)
        else:
            failed.append({"id": id_, "error": _first_line(r)})
    out: dict[str, Any] = {"uninstalled": uninstalled, "failed": failed}
    if failed:
        return {**out, "marketplace": "skipped"}
    lst = _run(runner, ["plugin", "marketplace", "list", "--json"], env)
    known = _entries(lst.stdout) if lst.code == 0 else None
    if known is None:
        return {**out, "marketplace": "unsupported", "marketplaceError": "unparseable marketplace list" if lst.code == 0 else _first_line(lst)}
    if not any(e.get("name") == MARKETPLACE or e.get("id") == MARKETPLACE for e in known):
        return {**out, "marketplace": "absent"}
    rm = _run(runner, ["plugin", "marketplace", "remove", MARKETPLACE], env)
    return {**out, "marketplace": "removed"} if rm.code == 0 else {**out, "marketplace": "failed", "marketplaceError": _first_line(rm)}


def plugin_data_dir(claude_dir: str) -> list[str]:
    """Candidate plugin data dirs: <claude_dir>/plugins/data/odd-claude-*, sorted."""
    base = os.path.join(claude_dir, "plugins", "data")
    try:
        return sorted(e.path for e in os.scandir(base) if e.is_dir() and e.name.startswith("odd-claude-"))
    except OSError:
        return []


def migrate_plugin_state(from_dir: str, data_dir: str) -> dict[str, list[str]]:
    """Copies the persisted state files that are missing in `data_dir`; existing files are never overwritten."""
    copied: list[str] = []
    skipped: list[str] = []
    for name in STATE_FILES:
        src = os.path.join(from_dir, name)
        if not os.path.exists(src):
            continue
        dest = os.path.join(data_dir, name)
        if os.path.exists(dest):
            skipped.append(name)
            continue
        with open(src, "rb") as f:
            atomic_write_file(dest, f.read())
        copied.append(name)
    return {"copied": copied, "skipped": skipped}
