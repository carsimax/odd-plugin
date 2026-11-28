"""Single hook entrypoint: `python -m odd_claude.hooks.run <event>` (port of v9 hooks/run.ts, equivalent to `node dist/hooks/run.js <event>`).
Reads the hook JSON on stdin, dispatches to the handler registered for <event>, prints the handler's JSON output (one line).
Fails safe: any error is logged under the data dir and the process exits 0 with no output. Stop is the only hook that may block."""
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..lib.js import js_json_loads, js_stringify, js_trim
from ..lib.state import StateOptions, log_error

HookInput = dict[str, Any]
HookOutput = dict[str, Any]
Handler = Callable[[HookInput, StateOptions], "HookOutput | None"]
Handlers = Mapping[str, Handler]


@dataclass(frozen=True)
class RunResult:
    exit_code: int
    stdout: str


#: The first property each v9 handler reads, so a `null` payload logs the same message as v9 (default `session_id`).
_FIRST_READ = {"PreToolUse": "tool_name", "StopFailure": "error"}


def parse_input(stdin: str, event: str = "") -> HookInput:
    """`JSON.parse(stdin)` (empty stdin is `{}`) as a handler reads it: `null` fails like reading a property of null (v9's message), any other non-object reads as `{}`."""
    parsed = {} if js_trim(stdin) == "" else js_json_loads(stdin)
    if parsed is None:
        raise TypeError(f"Cannot read properties of null (reading '{_FIRST_READ.get(event, 'session_id')}')")
    return parsed if isinstance(parsed, dict) else {}


def dispatch(event: str, stdin: str, opts: StateOptions, resolve: Callable[[str], Handler | None]) -> RunResult:
    """Shared by the eager and the lazy runner: unknown event or any error is silent with exit 0; errors are logged under the data dir."""
    handler = resolve(event)
    if handler is None:
        return RunResult(0, "")
    try:
        out = handler(parse_input(stdin, event), opts)
        return RunResult(0, "" if out is None else js_stringify(out))
    except Exception as err:  # noqa: BLE001
        log_error(f"{event}: {err}", opts)
        return RunResult(0, "")


def run_hook(event: str, stdin: str, opts: StateOptions | None = None, handlers: Handlers | None = None) -> RunResult:
    """Dispatch with every handler loaded eagerly (`handlers.py`) unless `handlers` is given."""
    if handlers is None:
        from .handlers import handlers as eager

        handlers = eager
    return dispatch(event, stdin, opts or StateOptions(), lambda e: handlers.get(e))


def main() -> int:
    """The process entry: never raises, always returns the exit code (0)."""
    try:
        event = sys.argv[1] if len(sys.argv) > 1 else ""
        try:
            stdin = sys.stdin.buffer.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            stdin = ""  # no stdin: treat as empty
        from .lazy import run_hook_lazy

        result = run_hook_lazy(event, stdin)
        if result.stdout != "":
            sys.stdout.buffer.write((result.stdout + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
        return result.exit_code
    except Exception:  # noqa: BLE001
        return 0  # fail safe


if __name__ == "__main__":
    sys.exit(main())
