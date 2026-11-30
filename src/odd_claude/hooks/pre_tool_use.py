"""PreToolUse: the blocking guards of `lib/guards` (hard-deny Bash commands, sensitive paths, child safety, odd-jd-fix admission; deny only, never ask), then the advisory
notices (port of v9 hooks/pre-tool-use.ts): the RDD delivery notice (Bash `git push`, `gh pr create|merge`, with RDD on and an unreviewed
candidate) and the S4a/S4b notices of `lib/advisory_notices.py`, combined into ONE additionalContext. A guard decision carries the notices as additionalContext;
the notices themselves never block. On any failure the output is empty. The Stop settle reminder may block too."""
from ..lib.advisory_notices import advisory_notice
from ..lib.guards import guard_decision, pre_tool_output
from ..lib.state import StateOptions
from .run import HookInput, HookOutput


def pre_tool_use(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    notices = [n for n in (_delivery_of(input, opts), advisory_notice(input, opts)) if n is not None]
    return pre_tool_output(guard_decision(input, opts), notices)


def _delivery_of(input: HookInput, opts: StateOptions | None) -> str | None:
    if input.get("tool_name") != "Bash":
        return None
    tool_input = input.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    cwd = input.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd != "" else None
    if not isinstance(command, str) or cwd is None:
        return None
    if "push" not in command and "pr" not in command:  # cheap superset of gate's delivery verbs: skip its ~17 ms import
        return None
    from ..review.gate import delivery_notice  # lazy: only a Bash command with a cwd can be a delivery

    return delivery_notice({"cwd": cwd, "command": command}, opts)
