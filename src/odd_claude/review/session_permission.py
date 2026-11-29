"""Session standing permission (upstream `review-session-standing-permission.ts`). The human grants it by choosing the session option of
the consent question; afterwards `review_start` in THAT session answers consent `granted` itself. No pass limit.

Keyed to the Git common dir, so the worktrees of one clone share it: `<git-common-dir>/odd-plugin/session-permission.json` holds
`{schema, sessions: {<session id>: {epoch}}}`. A session is the lifetime of one review MCP server (Claude Code starts one per session).
Epoch: the global RDD mode epoch (bumped by every global mode change, mode.py) at grant time. A grant counts only while its epoch
equals the current one; a clone mode change deletes the clone's file. Writers serialize under the existing store lock; reads never
raise (anything unreadable grants nothing)."""
import os
from typing import Any

from ..lib.js import js_json_loads, js_stringify
from ..lib.state import StateOptions, atomic_write_file
from ._paths import js_join, mkdirp
from .lock import with_store_lock
from .snapshot import resolve_repository

PERMISSION_SCHEMA = "odd-claude.review-session-permission/v1"
_MAX_BYTES = 64 * 1024
_MAX_SESSIONS = 64


def _file(common_dir: str) -> str:
    return js_join(common_dir, "odd-plugin", "session-permission.json")


def _lock_root(common_dir: str) -> str:
    return js_join(common_dir, "odd-plugin", "session-permission")


def _read(common_dir: str) -> dict[str, dict]:
    try:
        path = _file(common_dir)
        if os.path.getsize(path) > _MAX_BYTES:
            return {}
        with open(path, encoding="utf-8") as f:
            v = js_json_loads(f.read())
    except (OSError, ValueError, RecursionError):
        return {}
    sessions = v.get("sessions") if isinstance(v, dict) and v.get("schema") == PERMISSION_SCHEMA else None
    return {k: e for k, e in sessions.items() if isinstance(e, dict)} if isinstance(sessions, dict) else {}


def _epoch(opts: StateOptions | None) -> int:
    from .mode import global_mode_epoch  # mode.py imports this module

    return global_mode_epoch(opts)


def grant_session_permission(cwd: str, session: str, opts: StateOptions | None = None) -> None:
    common = resolve_repository(cwd)["commonDir"]
    epoch = _epoch(opts)
    mkdirp(js_join(common, "odd-plugin"), 0o700)

    def write() -> None:
        sessions = {k: e for k, e in _read(common).items() if e.get("epoch") == epoch and k != session}
        sessions = dict(list(sessions.items())[-(_MAX_SESSIONS - 1):])
        sessions[session] = {"epoch": epoch}
        atomic_write_file(_file(common), js_stringify({"schema": PERMISSION_SCHEMA, "sessions": sessions}) + "\n", 0o600)

    with_store_lock(_lock_root(common), write)


def has_session_permission(cwd: str, session: str, opts: StateOptions | None = None) -> bool:
    try:
        common = resolve_repository(cwd)["commonDir"]
        entry: Any = _read(common).get(session)
        return isinstance(entry, dict) and entry.get("epoch") == _epoch(opts)
    except Exception:  # noqa: BLE001 - a permission that cannot be proven is not granted
        return False


def revoke_clone_permissions(common_dir: str) -> None:
    """A clone mode change revokes every grant of the clone."""
    if os.path.lexists(_file(common_dir)):
        with_store_lock(_lock_root(common_dir), lambda: os.path.lexists(_file(common_dir)) and os.unlink(_file(common_dir)))
