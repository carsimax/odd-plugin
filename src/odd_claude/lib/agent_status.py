"""Agent status file (port of v9 lib/agent-status.ts, R70): <data>/status/<session>.json, rewritten atomically at SessionStart,
UserPromptSubmit, Stop and SessionEnd so any terminal tool can read what the session is doing. A file older than 30 s is stale."""
import os
from datetime import UTC, datetime
from typing import Any

from .js import js_stringify
from .state import StateOptions, atomic_write_file, log_error, resolve_data_dir, safe_segment

AGENT_STATUS_SCHEMA = "odd-claude.agent-status/v1"


def agent_status_path(session_id: str, opts: StateOptions | None = None) -> str:
    return os.path.join(resolve_data_dir(opts), "status", f"{safe_segment(session_id)}.json")


def write_agent_status(session_id: str, state: str, cwd: str | None, opts: StateOptions | None = None) -> None:
    """Atomic private write (0600). Raises when the status dir is a symlink or not a directory."""
    data = resolve_data_dir(opts)
    d = os.path.join(data, "status")
    os.makedirs(data, exist_ok=True)
    try:
        os.lstat(d)
        if os.path.islink(d) or not os.path.isdir(d):
            raise OSError(f"unsafe status dir: {d}")
    except FileNotFoundError:
        os.mkdir(d, 0o700)
    updated = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    body = {"schema": AGENT_STATUS_SCHEMA, "session": session_id, "cwd": cwd, "state": state, "updatedAt": updated}
    atomic_write_file(agent_status_path(session_id, opts), js_stringify(body, 2) + "\n", 0o600)


def record_agent_status(input: dict[str, Any], state: str, opts: StateOptions | None = None) -> None:
    """Hook-side wrapper: needs a session id, never raises, logs a failure."""
    sid = input.get("session_id")
    if not isinstance(sid, str) or sid == "":
        return
    try:
        cwd = input.get("cwd")
        write_agent_status(sid, state, cwd if isinstance(cwd, str) else None, opts)
    except Exception as err:
        log_error(f"agent status ({state}): {err}", opts)
