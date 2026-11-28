"""Write path of /odd-setup (port of v9 lib/setup-fs.ts). Real filesystem; callers (tests/CLI) pick the paths.
Order on apply: validate/plan -> backup original (atomic) -> record state -> atomic write.

Filesystem errors keep node's message shape (`EACCES: permission denied, open '<path>'`), because v9 prints them in `error: ...` lines.
shortcut: only the common errno codes have node's wording; others fall back to the lowercased libc text."""
import errno
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..review._paths import js_join, mkdirp
from .deny_profile import DenyPlan, deny_rules_in, plan_deny_profile
from .js import js_json_loads
from .setup import BACKUP_NAME_RE, NO_CHANGES, backup_file_name, plan_mode_change, unified_diff
from .state import StateOptions, atomic_write_file, read_plugin_state, write_plugin_state

_NODE_TEXT = {
    "EACCES": "permission denied", "EPERM": "operation not permitted", "ENOENT": "no such file or directory", "EISDIR": "illegal operation on a directory",
    "ENOTDIR": "not a directory", "EEXIST": "file already exists", "EROFS": "read-only file system", "ENOSPC": "no space left on device",
    "ELOOP": "too many symbolic links encountered", "EMFILE": "too many open files", "ENAMETOOLONG": "name too long", "ENOTEMPTY": "directory not empty",
}


def node_fs_message(e: OSError, syscall: str | None = None) -> str:
    """node's `Error.message` for a failed fs call: `CODE: text, syscall 'path'` (`'a' -> 'b'` for two paths)."""
    code = errno.errorcode.get(e.errno or 0)
    if code is None:
        return str(e)
    text = _NODE_TEXT.get(code) or os.strerror(e.errno).lower()
    paths = f" '{e.filename}'" + (f" -> '{e.filename2}'" if e.filename2 else "") if e.filename else ""
    sys_call = syscall or ("rename" if e.filename2 else "open")
    return f"{code}: {text}, {sys_call}{paths}"


def error_message(e: BaseException) -> str:
    return node_fs_message(e) if isinstance(e, OSError) and e.errno else str(e)


def read_file(path: str) -> bytes:
    """`readFileSync(path)`: a directory fails on read (not open) and without the path, like node."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except IsADirectoryError:
        raise OSError("EISDIR: illegal operation on a directory, read") from None
    except OSError as e:
        raise OSError(node_fs_message(e, "open")) from None


@dataclass
class SetupOptions:
    settings_path: str
    data_dir: str
    now: datetime | None = None


@dataclass
class ApplyResult:
    status: str  # "applied" | "unchanged" | "error"
    diff: str
    backup_path: str | None = None
    error: str | None = None


@dataclass
class RestorePlan:
    ok: bool
    changed: bool = False
    diff: str = ""
    backup_path: str = ""
    content: bytes = b""
    error: str = ""


@dataclass
class Target:
    ok: bool
    path: str = ""
    error: str = ""


def _read_current(path: str) -> bytes | None:
    return read_file(path) if os.path.exists(path) else None


def backups_dir(data_dir: str) -> str:
    return js_join(data_dir, "backups")


def list_backups(data_dir: str) -> list[str]:
    """Backup file names, newest first (names embed a sortable timestamp)."""
    try:
        return sorted((f for f in os.listdir(backups_dir(data_dir)) if BACKUP_NAME_RE.match(f)), reverse=True)
    except OSError:
        return []


def _is_loop(path: str) -> bool:
    try:
        os.stat(path)
    except OSError as e:
        return e.errno == errno.ELOOP
    return False


def resolve_target(path: str) -> Target:
    """Follows a symlinked settings file so the link is kept and its target updated."""
    syscall = "lstat"
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            syscall = "stat" if _is_loop(path) else "lstat"  # node's realpath reports a symlink loop from its stat call
            return Target(True, os.path.realpath(path, strict=True))
    except FileNotFoundError:
        return Target(True, path)  # the path itself is missing (will be created), or a dangling link
    except OSError as e:
        return Target(False, error=f"cannot inspect {path}: {node_fs_message(e, syscall)}")
    return Target(True, path)


def not_writable(path: str) -> str | None:
    """Error text when an existing target cannot be written by this user; None when fine."""
    if not os.path.exists(path) or os.access(path, os.W_OK):
        return None
    return f"{path} is not writable by this user (read-only?); refusing to overwrite it"


def _write_backup(data_dir: str, original: bytes, now: datetime) -> str:
    d = backups_dir(data_dir)
    path = js_join(d, backup_file_name(now))
    n = 1
    while os.path.exists(path):
        path = js_join(d, backup_file_name(now).removesuffix(".json") + f"-{n}.json")
        n += 1
    try:
        mkdirp(d, 0o700)
    except OSError as e:  # node's mkdir names the leaf; a real errno (EACCES, ENOSPC...) is kept, the EEXIST cases are told apart as node does
        if e.errno == errno.EEXIST:
            if e.filename != d:
                raise OSError(f"ENOTDIR: not a directory, mkdir '{d}'") from None  # an ancestor is a file
            if os.path.islink(d):
                raise OSError(f"ENOENT: no such file or directory, mkdir '{d}'") from None  # dangling symlink (a live one is a directory)
        e.filename = d
        raise OSError(node_fs_message(e, "mkdir")) from None
    atomic_write_file(path, original, 0o600)
    return path


def _opts(data_dir: str) -> StateOptions:
    return StateOptions(data_dir=js_join(data_dir))  # node's join normalizes `..` and `//`; state.py's os.path.join would create the dirs in between


def _record(data_dir: str, backup_path: str) -> None:
    prev = read_plugin_state("setup", _opts(data_dir))
    backups = prev["backups"] if isinstance(prev.get("backups"), list) else []
    write_plugin_state("setup", {**prev, "lastBackup": backup_path, "backups": [*backups, backup_path]}, _opts(data_dir))


def file_mode(path: str) -> int | None:
    return stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else None


def _commit(opts: SetupOptions, target: str, content: str | bytes, diff: str, what: str, after_write: Callable[[], None] | None = None) -> ApplyResult:
    """Shared tail of apply/restore: backup current, record state, atomic write keeping the mode."""
    backup_path: str | None = None
    try:
        cur = _read_current(target)
        if cur is not None:
            backup_path = _write_backup(opts.data_dir, cur, opts.now or datetime.now().astimezone())
            _record(opts.data_dir, backup_path)
        atomic_write_file(target, content, file_mode(target))
        if after_write:
            try:
                after_write()
            except Exception as err:  # noqa: BLE001
                undo = f"run `--restore {os.path.basename(backup_path)} --apply` to undo it" if backup_path else "undo it by hand (there was no previous file to restore)"
                return ApplyResult(
                    "error", diff,
                    error=f"{what}: settings were written, but ownership of the deny profile rules was not recorded ({error_message(err)}); fix the data dir and {undo}, or remove the rules by hand",
                    backup_path=backup_path,
                )
        return ApplyResult("applied", diff, backup_path)
    except Exception as err:  # noqa: BLE001
        kept = f"; backup kept at {backup_path}" if backup_path else ""
        return ApplyResult("error", diff, error=f"{what} failed: {error_message(err)}{kept}; settings left as they were", backup_path=backup_path)


def lstat_dangling(path: str, resolved: str) -> bool:
    """A symlink whose target does not exist: realpath would have thrown, so the path is unchanged."""
    try:
        return stat.S_ISLNK(os.lstat(path).st_mode) and not os.path.exists(resolved)
    except OSError:
        return False


def apply_mode(opts: SetupOptions, mode: str) -> ApplyResult:
    t = resolve_target(opts.settings_path)
    if not t.ok:
        return ApplyResult("error", NO_CHANGES, error=t.error)
    if lstat_dangling(opts.settings_path, t.path):
        return ApplyResult("error", NO_CHANGES, error=f"{opts.settings_path} is a dangling symlink")
    try:
        cur = _read_current(t.path)
    except OSError as err:
        return ApplyResult("error", NO_CHANGES, error=f"cannot read {t.path}: {error_message(err)}")
    plan = plan_mode_change(None if cur is None else cur.decode("utf-8", "replace"), mode, opts.settings_path)
    if not plan.ok:
        return ApplyResult("error", NO_CHANGES, error=plan.error)
    if not plan.changed:
        return ApplyResult("unchanged", plan.diff)
    nw = not_writable(t.path)
    if nw:
        return ApplyResult("error", plan.diff, error=nw)
    return _commit(opts, t.path, plan.after, plan.diff, "write")


def plan_restore(opts: SetupOptions, backup: str | None = None) -> RestorePlan:
    names = list_backups(opts.data_dir)
    name = names[0] if names and backup is None else backup if backup in names else None
    if name is None:
        return RestorePlan(False, error="no backups to restore" if backup is None else f'unknown backup "{backup}"; available: {", ".join(names) or "none"}')
    backup_path = js_join(backups_dir(opts.data_dir), name)
    content = read_file(backup_path)
    try:
        js_json_loads(content.decode("utf-8", "replace"))
    except ValueError:
        return RestorePlan(False, error=f"backup {name} is not valid JSON; refusing to restore it")
    try:
        cur = _read_current(opts.settings_path)
    except OSError as err:
        return RestorePlan(False, error=f"cannot read {opts.settings_path}: {error_message(err)}")
    same = cur is not None and cur == content
    diff = NO_CHANGES if same else unified_diff("" if cur is None else cur.decode("utf-8", "replace"), content.decode("utf-8", "replace"), opts.settings_path, f"{opts.settings_path} (restored from {name})")
    return RestorePlan(True, not same, diff, backup_path, content)


def apply_restore(opts: SetupOptions, backup: str | None = None) -> ApplyResult:
    """Restores atomically; the current file is backed up first so a restore is itself reversible."""
    plan = plan_restore(opts, backup)
    if not plan.ok:
        return ApplyResult("error", NO_CHANGES, error=plan.error)
    if not plan.changed:
        return ApplyResult("unchanged", plan.diff)
    t = resolve_target(opts.settings_path)
    if not t.ok:
        return ApplyResult("error", plan.diff, error=t.error)
    nw = not_writable(t.path)
    if nw:
        return ApplyResult("error", plan.diff, error=nw)
    restored = set(deny_rules_in(plan.content.decode("utf-8", "replace")))

    def forget_dropped() -> None:
        owned = read_deny_owned(opts.data_dir)
        kept = [r for r in owned if r in restored]
        if len(kept) != len(owned):
            _record_deny_owned(opts.data_dir, kept)

    return _commit(opts, t.path, plan.content, plan.diff, "restore", forget_dropped)


_DENY_OWNED_KEY = "denyProfileOwned"


def read_deny_owned(data_dir: str) -> list[str]:
    """Rules a previous `deny-profile install` recorded as added by it (empty when none)."""
    v = read_plugin_state("setup", _opts(data_dir)).get(_DENY_OWNED_KEY)
    return [r for r in v if isinstance(r, str)] if isinstance(v, list) else []


def _read_settings_text(path: str) -> tuple[str, str | None] | str:
    """(target, text) or an error message."""
    t = resolve_target(path)
    if not t.ok:
        return t.error
    if lstat_dangling(path, t.path):
        return f"{path} is a dangling symlink"
    try:
        cur = _read_current(t.path)
    except OSError as err:
        return f"cannot read {t.path}: {error_message(err)}"
    return t.path, None if cur is None else cur.decode("utf-8", "replace")


def plan_deny(opts: SetupOptions, action: str) -> DenyPlan:
    """Dry-run plan of the opt-in deny profile; same file reading rules as apply."""
    r = _read_settings_text(opts.settings_path)
    if isinstance(r, str):
        return DenyPlan(False, error=r)
    plan = plan_deny_profile(r[1], action, read_deny_owned(opts.data_dir), opts.settings_path)
    plan.target = r[0]
    return plan


def apply_deny_profile(opts: SetupOptions, action: str) -> ApplyResult:
    """Same safety as apply_mode: plan, backup, atomic write; ownership is recorded only after the write."""
    plan = plan_deny(opts, action)
    if not plan.ok:
        return ApplyResult("error", NO_CHANGES, error=plan.error)
    if not plan.changed:
        if plan.owned != read_deny_owned(opts.data_dir):
            _record_deny_owned(opts.data_dir, plan.owned)
        return ApplyResult("unchanged", plan.diff)
    nw = not_writable(plan.target)
    if nw:
        return ApplyResult("error", plan.diff, error=nw)
    return _commit(opts, plan.target, plan.after, plan.diff, "write", lambda: _record_deny_owned(opts.data_dir, plan.owned))


def _record_deny_owned(data_dir: str, owned: list[str]) -> None:
    prev: dict[str, Any] = read_plugin_state("setup", _opts(data_dir))
    write_plugin_state("setup", {**prev, _DENY_OWNED_KEY: owned}, _opts(data_dir))
