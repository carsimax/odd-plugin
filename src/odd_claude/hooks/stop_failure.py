"""R35 (odd-stop-failure; port of v9 hooks/stop-failure.ts): Claude Code ignores the output and exit code of StopFailure, so this hook is silent.
It logs the classified error and, for a recoverable one, arms a single advisory line (`--fallback-model` or `/model`, same provider only)
that the next UserPromptSubmit hands to the model while the cooldown runs."""
from ..lib.quota import classify_stop_failure, record_quota_failure
from ..lib.state import StateOptions, log_error
from ._js import nonempty_str
from .run import HookInput, HookOutput


def stop_failure(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    error = input.get("error") if isinstance(input.get("error"), str) else None
    details = input.get("error_details") if isinstance(input.get("error_details"), str) else None
    log_error(f"StopFailure: {classify_stop_failure(error, details)} ({'unknown' if error is None else error})", opts)
    session_id = nonempty_str(input.get("session_id"))
    if session_id is not None:
        try:
            record_quota_failure(session_id, {"error": error, "details": details}, opts)
        except Exception as err:  # noqa: BLE001
            log_error(f"StopFailure record: {err}", opts)
    return None
