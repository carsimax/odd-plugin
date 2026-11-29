"""Blocking PreToolUse guards restored from gentle-shell (S6): hard-deny and confirm-class Bash commands, sensitive paths and child safety, plus the
Judgment Day fix-dispatch admission (S5b) on the Agent tool launching `odd-jd-fix`.
`guard_decision` returns the `hookSpecificOutput` decision (`permissionDecision` deny or ask, with its reason) or None. It fails open on any
error, like every hook. Messages are the upstream ones with "Gentle AI" replaced by "odd-claude"."""
from collections.abc import Mapping
from typing import Any

from ..state import StateOptions
from .bash_policy import BLOCK, CONFIRM, evaluate_guarded_command, guarded_command_preview, guarded_command_title, load_runtime_guardrails_config
from .destructive import recognize_destructive_commands
from .sensitive import find_sensitive_tool_path, sanitize_terminal_text

DENY_MESSAGE = "odd-claude safety policy blocked a destructive shell command. Ask the user for an explicit safer plan."
CHILD_MESSAGE = "odd-claude child safety blocked a recognized destructive command. Return an explicit safer plan to the parent; children cannot authorize data loss."


def sensitive_path_message(path: str) -> str:
    return f"odd-claude safety policy blocked access to sensitive path: {sanitize_terminal_text(path)}. Ask the user for an explicit safer plan."


def _decision(kind: str, reason: str) -> dict[str, Any]:
    return {"hookEventName": "PreToolUse", "permissionDecision": kind, "permissionDecisionReason": reason}


def _truthy(v: Any) -> bool:
    return v not in (None, False, 0, "")


def guard_decision(input: Any, opts: StateOptions | None = None) -> dict[str, Any] | None:
    try:
        if not isinstance(input, dict):
            return None
        tool, tool_input = input.get("tool_name"), input.get("tool_input")
        if not isinstance(tool, str):
            return None
        path = find_sensitive_tool_path(tool, tool_input)
        if path is not None:
            return _decision("deny", sensitive_path_message(path))
        if tool in ("Agent", "Task") and isinstance(tool_input, dict) and tool_input.get("subagent_type") == "odd-jd-fix":
            from ..judgment_day.admission import reject_invalid_fix_dispatch  # loaded only for an odd-jd-fix launch

            reason = reject_invalid_fix_dispatch(tool_input)
            return None if reason is None else _decision("deny", reason)
        command = tool_input.get("command") if tool == "Bash" and isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            return None
        cwd = input.get("cwd")
        env: Mapping[str, str | None] | None = opts.env if opts else None
        evaluation = evaluate_guarded_command(command, load_runtime_guardrails_config(cwd if isinstance(cwd, str) else None, env))
        if evaluation.action == BLOCK:
            return _decision("deny", DENY_MESSAGE)
        # A subagent (the hook input carries agent_id) cannot authorize data loss: every recognized destructive command is refused.
        if _truthy(input.get("agent_id")) and recognize_destructive_commands(command):
            return _decision("deny", CHILD_MESSAGE)
        if evaluation.action == CONFIRM:
            title = "Allow recognized data-loss command?" if evaluation.data_loss else guarded_command_title(evaluation.key, evaluation.matches)
            return _decision("ask", f"odd-claude safety policy requires confirmation. {title} {guarded_command_preview(command, evaluation.trigger_index)}")
        return None
    except Exception:  # noqa: BLE001
        return None


def pre_tool_output(guard: dict[str, Any] | None, notices: list[str]) -> dict[str, Any] | None:
    """The PreToolUse hook output: the guard decision (if any) carrying the advisory notices as ONE additionalContext, or None when neither exists."""
    if guard is None and not notices:
        return None
    out = guard or {"hookEventName": "PreToolUse"}
    if notices:
        out = {**out, "additionalContext": "\n\n".join(notices)}
    return {"hookSpecificOutput": out}
