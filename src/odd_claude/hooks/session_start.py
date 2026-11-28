"""Records the session start in state (when a session id and data dir exist) and injects the odd-claude context (coordinator mode, background
policy, scratch dir, profile, integrations; static protocol lives in CLAUDE.md blocks) as additionalContext (port of v9 hooks/session-start.ts).
Runs for every source (startup, resume, clear, compact). On compact and resume it also appends a compact summary of the active feature
document (the odd/tasks file naming the current branch), so the work state survives the compaction; fail-soft."""
import os
from datetime import UTC, datetime

from ..lib.agent_status import record_agent_status
from ..lib.background_subagents import read_background_subagents
from ..lib.context import SessionContextInput, build_session_context, read_delegation_mode
from ..lib.feature_doc import active_feature_doc_summary
from ..lib.profiles import profile_context_line
from ..lib.scratch import create_session_scratch, sweep_stale_tombstones
from ..lib.session_integrations import real_integration_deps, run_session_integrations
from ..lib.state import StateOptions, log_error, prune_stale_session_files, update_session_state
from ..lib.terminal import title_sequence
from ..lib.transcript_path import record_transcript_path
from ._js import nonempty_str
from .run import HookInput, HookOutput


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def session_start(input: HookInput, opts: StateOptions | None = None) -> HookOutput:
    opts = opts or StateOptions()
    session_id = nonempty_str(input.get("session_id"))
    source = input.get("source")
    if session_id is not None:
        try:
            update_session_state(session_id, lambda s: {**s, "startedAt": _now_iso(), "source": source if isinstance(source, str) else None}, opts)
        except Exception:  # noqa: BLE001
            pass  # no data dir: the context must still be injected
    record_transcript_path(input, opts)
    env = opts.env if opts.env is not None else os.environ
    scratch_lines: list[str] = []
    if session_id is not None:
        sweep_stale_tombstones(opts)
        prune_stale_session_files(session_id, opts)
        try:
            d = create_session_scratch(session_id, opts)
            scratch_lines.append(f"Session scratch dir (R56): {d}. Use it for throwaway files; it is removed when the session ends. `/odd-scratch` shows it.")
        except Exception as err:  # noqa: BLE001
            log_error(f"SessionStart scratch: {err}", opts)
    record_agent_status(input, "idle", opts)
    # Detached registry refresh + trusted codegraph warm-up only when the host reports a project dir (never in tests without cwd).
    cwd = nonempty_str(input.get("cwd"))
    extra_lines = run_session_integrations(cwd, real_integration_deps(env.get("HOME") or os.path.expanduser("~"), env, lambda m: log_error(m, opts), opts))["extraLines"] if cwd is not None else []
    profile = profile_context_line(opts)
    base_context = build_session_context(
        SessionContextInput(
            delegation_mode=read_delegation_mode(opts),
            background_subagents=read_background_subagents(opts),
            extra_lines=[*scratch_lines, *extra_lines, *([profile] if profile else [])],
        )
    )
    reinject = active_feature_doc_summary(cwd) if source in ("compact", "resume") and cwd is not None else None
    additional_context = f"{base_context}\n\n{reinject}" if reinject else base_context
    raw_cwd = input.get("cwd")
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": additional_context}, "terminalSequence": title_sequence(raw_cwd if isinstance(raw_cwd, str) else None)}
