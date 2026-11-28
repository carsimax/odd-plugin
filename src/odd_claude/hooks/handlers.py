"""The eager handler registry: every handler statically imported. Only tests and tools that need the sync registry load this module
(`run_hook` does so by default); the hook process itself dispatches through `lazy.py`."""
from .post_tool_use import post_tool_use
from .pre_tool_use import pre_tool_use
from .run import Handler
from .session_end import session_end
from .session_start import session_start
from .stop import stop
from .stop_failure import stop_failure
from .subagents import subagent_start, subagent_stop
from .user_prompt_submit import user_prompt_submit

#: Eager twin of `LAZY_HANDLERS` (lazy.py is the registry; a test pins both against hooks.json).
handlers: dict[str, Handler] = {
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "PreToolUse": pre_tool_use,
    "PostToolUse": post_tool_use,
    "StopFailure": stop_failure,
    "Stop": stop,
    "SubagentStart": subagent_start,
    "SubagentStop": subagent_stop,
    "SessionEnd": session_end,
}
