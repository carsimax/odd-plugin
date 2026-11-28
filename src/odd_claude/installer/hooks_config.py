"""settings.json `hooks` for the global install (port of v9 installer/hooks-config.ts): entries mirror the payload hooks/hooks.json (events, matchers,
timeouts, async) with commands pointing at the installed Python entry. Ours are identified by the run command, so foreign hooks are never touched,
removed or reordered.
v10 difference: the command is `"<oddRoot>/venv/bin/python" -m odd_claude.hooks.run <Event>` (v9: `node "<oddRoot>/dist/hooks/run.js" <Event>`).
Removal recognises both shapes as ours, so a v9 install is migrated in place and a rollback to v9 can still clean up."""
import copy
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .managed_settings import Settings, WriteResult, update_settings_file

HookEntries = dict[str, list[dict[str, Any]]]

_PLUGIN_CODEGRAPH = "mcp__plugin_odd-claude_codegraph__.*"


def _root(odd_root: str) -> str:
    return re.sub(r"/+$", "", odd_root)


def _run_cmd(odd_root: str, event: str, shape: str = "v10") -> str:
    """`shape="v9"` is the node command, used when rolling back to v9 (whose own installer does not recognise the Python shape)."""
    if shape == "v9":
        return f'node "{_root(odd_root)}/dist/hooks/run.js" {event}'
    return f'"{_root(odd_root)}/venv/bin/python" -m odd_claude.hooks.run {event}'


def _markers(odd_root: str) -> list[str]:
    """Substrings that mark a hook command as ours: the v9 node shape and the v10 python shape."""
    r = _root(odd_root)
    return [f"{r}/dist/hooks/run.js", f'"{r}/venv/bin/python" -m odd_claude.hooks.run']


def _is_ours(hook: object, odd_root: str) -> bool:
    return isinstance(hook, dict) and isinstance(hook.get("command"), str) and any(m in hook["command"] for m in _markers(odd_root))


def build_hook_entries(odd_root: str, odd_home: str | None = None, default_odd_home: str | None = None, shape: str = "v10") -> HookEntries:
    with open(os.path.join(odd_root, "hooks", "hooks.json"), encoding="utf-8", errors="replace") as f:
        src = json.load(f)
    prefix = "" if odd_home == default_odd_home else f'ODD_CLAUDE_HOME="{odd_home}" '
    out: HookEntries = {}
    for event, groups in (src.get("hooks") or {}).items():
        built = []
        for g in groups:
            group = {**g, "hooks": [{**h, "command": f"{prefix}{_run_cmd(odd_root, event, shape)}"} for h in g["hooks"]]}
            if isinstance(g.get("matcher"), str):
                group["matcher"] = "|".join(m for m in g["matcher"].split("|") if m != _PLUGIN_CODEGRAPH)
            built.append(group)
        out[event] = built
    return out


def _strip_home(c: str) -> str:
    return re.sub(r'^ODD_CLAUDE_HOME="[^"]*" ', "", c)


def _same_run(a: str, b: str) -> bool:
    """Same hook script and event, ignoring the optional ODD_CLAUDE_HOME prefix."""
    return _strip_home(a) == _strip_home(b)


def merge_hooks(settings: Settings, entries: HookEntries) -> Settings:
    """Adds our groups (refreshing them in place when already present); pure, returns a new settings object."""
    out = copy.deepcopy(settings)
    hooks: dict[str, Any] = out["hooks"] if isinstance(out.get("hooks"), dict) else {}
    for event, groups in entries.items():
        existing = hooks[event] if isinstance(hooks.get(event), list) else []
        our_run = [h["command"] for g in groups for h in g["hooks"]]

        def is_our_hook(h: object) -> bool:
            return isinstance(h, dict) and isinstance(h.get("command"), str) and any(_same_run(c, h["command"]) for c in our_run)

        nxt: list[Any] = []
        pending = copy.deepcopy(groups)
        for g in existing:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list) or not any(is_our_hook(h) for h in g["hooks"]):
                nxt.append(g)
                continue
            # Our group (possibly sharing a group with foreign hooks): keep the foreign part, refresh ours in place.
            rest = [h for h in g["hooks"] if not is_our_hook(h)]
            if rest:
                nxt.append({**g, "hooks": rest})
            if pending:
                nxt.append(pending.pop(0))
        nxt.extend(pending)
        hooks[event] = nxt
    out["hooks"] = hooks
    return out


def unmerge_hooks(settings: Settings, odd_root: str) -> Settings:
    """Removes exactly our hook commands (either shape) and drops groups, events and the `hooks` key that become empty."""
    out = copy.deepcopy(settings)
    if not isinstance(out.get("hooks"), dict):
        return out
    hooks = out["hooks"]
    touched = False
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue
        kept: list[Any] = []
        for g in groups:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list) or not any(_is_ours(h, odd_root) for h in g["hooks"]):
                kept.append(g)
                continue
            touched = True
            rest = [h for h in g["hooks"] if not _is_ours(h, odd_root)]
            if rest:
                kept.append({**g, "hooks": rest})
        if kept:
            hooks[event] = kept
        elif groups:
            del hooks[event]
    if touched and not hooks:
        del out["hooks"]
    return out


@dataclass
class HooksOpts:
    settings_path: str
    backup_dir: str
    odd_root: str
    #: Only install needs these; equal (or both None) means no ODD_CLAUDE_HOME prefix.
    odd_home: str | None = None
    default_odd_home: str | None = None
    now: datetime | None = None
    #: "v10" (Python command) or "v9" (node command, for rollback).
    shape: str = "v10"


def _replace_with(target: Settings, nxt: Settings) -> None:
    target.clear()
    target.update(nxt)


def install_hooks(opts: HooksOpts) -> WriteResult:
    entries = build_hook_entries(opts.odd_root, opts.odd_home, opts.default_odd_home, opts.shape)
    return update_settings_file(opts, lambda s: _replace_with(s, merge_hooks(unmerge_hooks(s, opts.odd_root), entries)))


def uninstall_hooks(opts: HooksOpts) -> WriteResult:
    return update_settings_file(opts, lambda s: _replace_with(s, unmerge_hooks(s, opts.odd_root)))
