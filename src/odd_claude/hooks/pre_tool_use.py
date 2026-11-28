"""PreToolUse notices, all advisory (port of v9 hooks/pre-tool-use.ts): the RDD delivery notice (Bash `git push`, `gh pr create|merge`, with RDD
on and an unreviewed candidate) and the S4a/S4b notices of `lib/advisory_notices.py`. They combine into ONE additionalContext. It never
refuses or blocks: the call always runs, and in every other case (or on any failure) the output is empty. Only the Stop settle reminder may block."""
from ..lib.advisory_notices import advisory_notice
from ..lib.state import StateOptions
from ..review.gate import delivery_notice
from .run import HookInput, HookOutput


def pre_tool_use(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    notices = [n for n in (_delivery_of(input, opts), advisory_notice(input, opts)) if n is not None]
    if not notices:
        return None
    notice = "\n\n".join(notices)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": notice}}


def _delivery_of(input: HookInput, opts: StateOptions | None) -> str | None:
    if input.get("tool_name") != "Bash":
        return None
    tool_input = input.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    cwd = input.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd != "" else None
    if not isinstance(command, str) or cwd is None:
        return None
    return delivery_notice({"cwd": cwd, "command": command}, opts)
