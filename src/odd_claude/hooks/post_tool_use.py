"""R14 exploration budget + R34 context backstop (port of v9 hooks/post-tool-use.ts). ADVISORY ONLY: the only output is
hookSpecificOutput.additionalContext; it never blocks, asks or refuses, and any error is swallowed by the dispatcher.
Main thread only (subagent calls carry agent_id; agent_type alone only means a `--agent` session). The exploration notice needs coordinator mode ON."""
import os

from ..lib.context import read_delegation_mode
from ..lib.context_backstop import check_context_backstop
from ..lib.exploration_budget import is_exploration_tool, record_exploration
from ..lib.state import StateOptions
from ._js import nonempty_str, truthy
from .run import HookInput, HookOutput


def post_tool_use(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    opts = opts or StateOptions()
    session_id = nonempty_str(input.get("session_id"))
    tool_name = input.get("tool_name")
    if session_id is None or not isinstance(tool_name, str):
        return None
    if truthy(input.get("agent_id")):
        return None
    full = read_delegation_mode(opts) == "full"
    notices: list[str] = []
    if is_exploration_tool(tool_name):
        n = record_exploration(session_id, input.get("tool_response"), full, opts)
        if n:
            notices.append(n)
    b = check_context_backstop(session_id, input.get("transcript_path"), full, opts.env if opts.env is not None else os.environ, opts)
    if b:
        notices.append(b)
    if not notices:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\n\n".join(notices)}}
