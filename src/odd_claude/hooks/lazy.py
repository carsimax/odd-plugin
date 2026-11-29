"""Lazy dispatch of the hook process (port of v9 hooks/lazy.ts): each event imports only the handler it needs, on demand, so a cheap event
never loads the review engine or another event's handler. Same contract as `run_hook`: fail safe, exit 0, same output bytes.

PreToolUse and Stop are guarded by the global RDD switch (the blocking guards of lib/guards run on every PreToolUse, RDD or not): a clone override can only disable, so with the global switch not on (unset, off,
unreadable, corrupt) the gate allows and Stop stays silent whatever the command or the repository. Those two answer without loading the
gate, the settle engine and its risk/status/start dependencies; with the switch on, the full handler runs."""
import importlib

from ..lib.state import StateOptions, log_error
from .run import Handler, RunResult, dispatch


def _handler(module: str, name: str) -> Handler:
    def call(input, opts):
        # the module attribute is read at call time (the fail-open tests patch it)
        return getattr(importlib.import_module(f"{__package__}.{module}"), name)(input, opts)

    return call


def _pre_tool_use(input, opts):
    try:
        from ..review.mode import is_global_mode_on

        if not is_global_mode_on(opts):
            from ..lib.advisory_notices import advisory_notice
            from ..lib.guards import guard_decision, pre_tool_output

            # The guards (S6) are not RDD-gated: they run here too, without loading the review engine.
            notice = advisory_notice(input, opts)
            return pre_tool_output(guard_decision(input, opts), [] if notice is None else [notice])
    except Exception:  # noqa: BLE001
        pass  # the guard is only an optimization: if it cannot run, the full handler decides
    return _handler("pre_tool_use", "pre_tool_use")(input, opts)


def _stop(input, opts):
    # Same order as `stop()`: the status write first (a failure there is the dispatcher's), then the guarded settle reminder.
    from ..lib import agent_status

    agent_status.record_agent_status(input, "idle", opts)
    try:
        from ..review.mode import is_global_mode_on

        if not is_global_mode_on(opts):
            return None
        return _handler("stop", "settle_reminder")(input, opts)
    except Exception as err:  # noqa: BLE001
        log_error(f"Stop settle: {err}", opts)
        return None


#: One loader per registered event (the single registry; a test pins it against hooks.json and the eager `handlers.py`).
LAZY_HANDLERS: dict[str, Handler] = {
    "SessionStart": _handler("session_start", "session_start"),
    "UserPromptSubmit": _handler("user_prompt_submit", "user_prompt_submit"),
    "PostToolUse": _handler("post_tool_use", "post_tool_use"),
    "StopFailure": _handler("stop_failure", "stop_failure"),
    "SubagentStart": _handler("subagents", "subagent_start"),
    "SubagentStop": _handler("subagents", "subagent_stop"),
    "SessionEnd": _handler("session_end", "session_end"),
    "PreToolUse": _pre_tool_use,
    "Stop": _stop,
}


def run_hook_lazy(event: str, stdin: str, opts: StateOptions | None = None) -> RunResult:
    """`run_hook` with lazily loaded handlers."""
    return dispatch(event, stdin, opts or StateOptions(), lambda e: LAZY_HANDLERS.get(e))
