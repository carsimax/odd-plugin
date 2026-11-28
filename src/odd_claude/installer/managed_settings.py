"""Generic, reversible edits of ~/.claude/settings.json (port of v9 installer/managed-settings.ts).
Order on every write: parse (abort on invalid JSON) -> compute -> backup original (0600) -> record state -> atomic write.
Ownership ledger: <oddHome>/settings-state.json remembers, per JSON path, the value we replaced and the value we wrote, so restore only undoes what is still ours."""
import copy
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..lib.js import js_json_loads, js_stringify, js_trim
from ..lib.setup import backup_file_name
from ..lib.setup_fs import error_message, file_mode, lstat_dangling, not_writable, read_file, resolve_target
from ..lib.state import atomic_write_file

Settings = dict[str, Any]
#: `{"path": [...], "value": ...}`
SettingsChange = dict[str, Any]
OddState = dict[str, Any]


@dataclass
class ManagedPaths:
    settings_path: str
    state_path: str
    backup_dir: str
    now: datetime | None = None


@dataclass
class WriteResult:
    status: str  # "applied" | "unchanged" | "error"
    backup_path: str | None = None
    error: str | None = None


@dataclass
class ApplyManagedResult(WriteResult):
    changed: list[list[str]] = field(default_factory=list)


@dataclass
class RestoreManagedResult(WriteResult):
    restored: list[list[str]] = field(default_factory=list)
    #: `{"path": [...], "reason": str}`
    kept: list[dict[str, Any]] = field(default_factory=list)


def _is_object(v: object) -> bool:
    return isinstance(v, dict)


def key_of(path: list[str]) -> str:
    return js_stringify(path)


def deep_equal(a: Any, b: Any) -> bool:
    """`isDeepStrictEqual` for JSON values: true is not 1, key order is ignored, 1 equals 1.0."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(deep_equal(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(deep_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def read_odd_state(state_path: str) -> OddState:
    try:
        raw = read_file(state_path).decode("utf-8", "replace")
    except OSError as e:
        if isinstance(e, FileNotFoundError) or "ENOENT" in str(e):
            return {}
        raise
    try:
        parsed = js_json_loads(raw)
    except ValueError:
        raise ValueError(f"settings state {state_path} is not valid JSON; fix or remove it before continuing") from None
    return parsed if isinstance(parsed, dict) else {}


def write_odd_state(state_path: str, state: OddState) -> None:
    atomic_write_file(state_path, js_stringify({**state, "version": 1}, 2) + "\n", 0o600)


def _load_settings(settings_path: str) -> tuple[Settings, bool, str] | str:
    """(settings, existed, target) or an error string."""
    t = resolve_target(settings_path)
    if not t.ok:
        return t.error
    if lstat_dangling(settings_path, t.path):
        return f"{settings_path} is a dangling symlink"
    if not os.path.exists(t.path):
        return {}, False, t.path
    try:
        raw = read_file(t.path).decode("utf-8", "replace")
    except OSError as err:
        return f"cannot read {t.path}: {error_message(err)}"
    if js_trim(raw) == "":
        return {}, True, t.path
    try:
        parsed = js_json_loads(raw)
    except ValueError as err:
        return f"{settings_path} is not valid JSON ({err}); refusing to modify it"
    if not isinstance(parsed, dict):
        return f"{settings_path} is not a JSON object; refusing to modify it"
    return parsed, True, t.path


def _write_backup(backup_dir: str, original: bytes, now: datetime) -> str:
    path = os.path.join(backup_dir, backup_file_name(now))
    n = 1
    while os.path.exists(path):
        path = os.path.join(backup_dir, backup_file_name(now).removesuffix(".json") + f"-{n}.json")
        n += 1
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    atomic_write_file(path, original, 0o600)
    return path


def update_settings_file(paths: Any, mutate: Callable[[Settings], str | None], before_write: Callable[[], None] | None = None) -> WriteResult:
    """Shared transaction: load, run `mutate` on a copy, and when the result differs back up the original and write it atomically.
    `paths` needs `settings_path`, `backup_dir` and optionally `now`. `before_write` runs after the backup and before the write (state recording).
    `mutate` may return an error string to abort without writing."""
    loaded = _load_settings(paths.settings_path)
    if isinstance(loaded, str):
        return WriteResult("error", error=loaded)
    settings, existed, target = loaded
    nxt = copy.deepcopy(settings)
    err = mutate(nxt)
    if isinstance(err, str):
        return WriteResult("error", error=err)
    if deep_equal(nxt, settings):
        return WriteResult("unchanged")
    nw = not_writable(target)
    if nw:
        return WriteResult("error", error=nw)
    backup_path: str | None = None
    try:
        if existed:
            backup_path = _write_backup(paths.backup_dir, read_file(target), getattr(paths, "now", None) or datetime.now(timezone.utc))
        if before_write:
            before_write()
        atomic_write_file(target, js_stringify(nxt, 2) + "\n", file_mode(target))
        return WriteResult("applied", backup_path)
    except Exception as e:  # noqa: BLE001
        kept = f"; backup kept at {backup_path}" if backup_path else ""
        return WriteResult("error", backup_path, f"write failed: {error_message(e)}{kept}; settings left as they were")


def _get_at(root: Settings, path: list[str]) -> tuple[bool, Any]:
    cur: Any = root
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return False, None
        cur = cur[k]
    return True, cur


def _set_at(root: Settings, path: list[str], value: Any) -> str | None:
    """Returns an error string when an intermediate value is not an object."""
    cur = root
    for k in path[:-1]:
        if k not in cur:
            cur[k] = {}
        nxt = cur[k]
        if not isinstance(nxt, dict):
            return f'settings key "{".".join(path[: path.index(k) + 1])}" is not an object; refusing to modify it'
        cur = nxt
    cur[path[-1]] = value
    return None


def _delete_at(root: Settings, path: list[str]) -> None:
    chain: list[dict] = [root]
    for k in path[:-1]:
        nxt = chain[-1].get(k)
        if not isinstance(nxt, dict):
            return
        chain.append(nxt)
    chain[-1].pop(path[-1], None)
    for i in range(len(chain) - 1, 0, -1):
        if not chain[i]:
            del chain[i - 1][path[i - 1]]


def apply_managed_settings(paths: ManagedPaths, changes: list[SettingsChange]) -> ApplyManagedResult:
    state = read_odd_state(paths.state_path)
    owned: dict[str, Any] = dict(state["settings"]) if isinstance(state.get("settings"), dict) else {}
    changed: list[list[str]] = []

    def mutate(s: Settings) -> str | None:
        for c in changes:
            k = key_of(c["path"])
            present, before = _get_at(s, c["path"])
            if not present or not deep_equal(before, c["value"]):
                changed.append(c["path"])
            # Ownership starts the first time we touch the path; later applies keep the original previous value.
            if k not in owned:
                owned[k] = {"path": c["path"], "previous": {"present": True, "value": copy.deepcopy(before)} if present else {"present": False}, "written": c["value"]}
            else:
                owned[k] = {**owned[k], "written": c["value"]}
            err = _set_at(s, c["path"], copy.deepcopy(c["value"]))
            if err:
                return err
        return None

    r = update_settings_file(paths, mutate, lambda: write_odd_state(paths.state_path, {**state, "settings": owned}))
    prev = state["settings"] if isinstance(state.get("settings"), dict) else {}
    if r.status == "unchanged" and not deep_equal(owned, prev):
        # Value was already in place (e.g. set by hand): still take ownership so uninstall removes what we asked for.
        write_odd_state(paths.state_path, {**state, "settings": owned})
    return ApplyManagedResult(r.status, r.backup_path, r.error, changed if r.status == "applied" else [])


def restore_managed_settings(paths: ManagedPaths, only: list[list[str]] | None = None) -> RestoreManagedResult:
    state = read_odd_state(paths.state_path)
    all_owned: dict[str, Any] = state["settings"] if isinstance(state.get("settings"), dict) else {}
    wanted = {key_of(p) for p in only} if only is not None else None
    entries = [(k, o) for k, o in all_owned.items() if wanted is None or k in wanted]
    if not entries:
        return RestoreManagedResult("unchanged")
    restored: list[list[str]] = []
    kept: list[dict[str, Any]] = []

    def mutate(s: Settings) -> str | None:
        for _, o in entries:
            present, cur = _get_at(s, o["path"])
            if present and deep_equal(cur, o["written"]):
                if o["previous"]["present"]:
                    err = _set_at(s, o["path"], copy.deepcopy(o["previous"]["value"]))
                    if err:
                        return err
                else:
                    _delete_at(s, o["path"])
                restored.append(o["path"])
            else:
                kept.append({"path": o["path"], "reason": f"{'.'.join(o['path'])} was changed after install; kept your value"})
        return None

    r = update_settings_file(paths, mutate)
    if r.status == "error":
        return RestoreManagedResult("error", r.backup_path, r.error)
    # Ownership of every handled path ends here, restored or kept.
    rest = {k: v for k, v in all_owned.items() if k not in {k2 for k2, _ in entries}}
    write_odd_state(paths.state_path, {**state, "settings": rest})
    return RestoreManagedResult(r.status, r.backup_path, r.error, restored, kept)


def install_output_style(paths: ManagedPaths) -> ApplyManagedResult:
    """Install sets `outputStyle: "odd"`, uninstall restores the previous value."""
    return apply_managed_settings(paths, [{"path": ["outputStyle"], "value": "odd"}])


def uninstall_output_style(paths: ManagedPaths) -> RestoreManagedResult:
    return restore_managed_settings(paths, [["outputStyle"]])
