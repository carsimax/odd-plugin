"""Advisory-only PreToolUse notices (port of v9 lib/advisory-notices.ts). Output is only hookSpecificOutput.additionalContext;
nothing here ever stops a tool call, and any error yields no output (fail open). Subagent calls carry agent_id."""
import math
import re
from typing import Any

from .context import read_delegation_mode
from .js import JS_WS
from .state import StateOptions

_WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
# JS regex parity: JS `\s` spelled out, ASCII `\b`.
_S = f"[{re.escape(JS_WS)}]"
_GIT_OWNED = re.compile(
    rf"\bgit\b[^;&|\n]*?{_S}(?:commit|push)(?={_S}|$)|\bgh\b[^;&|\n]*?{_S}pr{_S}+(?:create|merge)(?={_S}|$)", re.ASCII
)

COORDINATOR_WRITE_NOTICE = (
    "Coordinator mode is ON: you delegate repository writes to a bounded odd-worker through the Agent tool instead of editing files yourself. "
    "This is a reminder only; the call is not blocked."
)
SUBAGENT_GIT_NOTICE = (
    "Writers never commit, push or open or merge pull requests: the parent owns git. Report the change to the parent instead. "
    "This is a reminder only; the command is not blocked."
)


def _truthy(v: Any) -> bool:
    """JS `Boolean(v)` for JSON values."""
    if v is None or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return not (v == 0 or (isinstance(v, float) and math.isnan(v)))
    return True


def advisory_notice(input: Any, opts: StateOptions | None = None) -> str | None:
    """The advisory notice for one PreToolUse input, or None. Never raises, never writes."""
    try:
        if not isinstance(input, dict):
            return None
        subagent = _truthy(input.get("agent_id"))
        tool = input.get("tool_name")
        if not isinstance(tool, str):
            return None
        if tool in _WRITE_TOOLS:
            return COORDINATOR_WRITE_NOTICE if not subagent and read_delegation_mode(opts) == "full" else None
        if tool == "Bash" and subagent:
            ti = input.get("tool_input")
            command = ti.get("command") if isinstance(ti, dict) else None
            return SUBAGENT_GIT_NOTICE if isinstance(command, str) and _GIT_OWNED.search(command) else None
        return None
    except Exception:
        return None


def notice_output(*notices: str | None) -> dict | None:
    """Joins notices into one PreToolUse output (one additionalContext), or None when there are none."""
    present = [n for n in notices if n is not None]
    if not present:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(present)}}
