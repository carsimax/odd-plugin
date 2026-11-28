"""R09 (port of v9 hooks/subagents.ts): records the subagent start/stop in session state. Always silent: advisory, never blocks."""
from ..lib.state import StateOptions
from ..lib.subagents import record_subagent_start, record_subagent_stop
from .run import HookInput, HookOutput


def subagent_start(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    record_subagent_start(input, opts)
    return None


def subagent_stop(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    record_subagent_stop(input, opts)
    return None
