"""Per-turn reply-language anchor (R72; port of v9 hooks/user-prompt-submit.ts): quotes the start of the human's own prompt so the rule survives
long sessions and compaction. Silent for slash commands, shell escapes and empty prompts."""
from ..lib.agent_status import record_agent_status
from ..lib.context import build_prompt_anchor
from ..lib.exploration_budget import reset_exploration
from ..lib.quota import take_quota_advice
from ..lib.state import StateOptions, log_error
from ..lib.transcript_path import record_transcript_path
from ._js import nonempty_str
from .run import HookInput, HookOutput


def user_prompt_submit(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    session_id = nonempty_str(input.get("session_id"))
    # New turn: reset the per-turn exploration counters (R14). Never affects the output.
    if session_id is not None:
        # A lock timeout would skip the reset and leave the turn silenced; retry once before logging and moving on.
        for attempt in (1, 2):
            try:
                reset_exploration(session_id, opts)
                break
            except Exception as err:  # noqa: BLE001
                if attempt == 2:
                    log_error(f"UserPromptSubmit reset: {err}", opts)
    record_transcript_path(input, opts)
    record_agent_status(input, "working", opts)
    advice = take_quota_advice(session_id, opts) if session_id is not None else None
    additional_context = "\n\n".join(p for p in (build_prompt_anchor(input.get("prompt")), advice) if p is not None)
    if additional_context == "":
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": additional_context}}
