"""`python -m odd_claude.cli.coordinator [--action on|off|status] [--data-dir <dir>]` (port of v9 cli/coordinator.ts). Coordinator mode is a PROMPT
mode: it stores the delegation mode (on = full, off = organic) in plugin state and the session context states it. No hook enforces it.
Exit codes: 0 ok; 1 invalid action; 2 usage error / no data dir."""
import os
import sys
from collections.abc import Mapping

from ..lib.context import read_delegation_mode, write_delegation_mode
from ..lib.js import js_stringify
from ..lib.state import StateOptions, read_plugin_state
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main

USAGE = "usage: odd-claude coordinator [--action on|off|status] [--data-dir <dir>]"
ACTIONS = ["on", "off", "status"]
NOTE = "It is a prompt rule the orchestrator follows; no hook blocks edits."


def _usage_error(message: str) -> CliResult:
    return CliResult(2, "", f"error: usage: {message}\n{USAGE}")


def coordinator_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--action", "--data-dir"):
            v = argv[i + 1] if i + 1 < len(argv) else None
            if v is None or v == "" or v.startswith("--"):
                return _usage_error(f"{a} needs a value")
            i += 1
        else:
            return _usage_error(f"unknown argument {a}")
        i += 1
    opts = StateOptions(env=env_with_data_dir(argv, env))
    action = flag_value(argv, "--action") or "status"
    if action not in ACTIONS:
        return CliResult(1, "", f"error: invalid action {js_stringify(action)}; available actions: {', '.join(ACTIONS)}")
    if action != "status":
        write_delegation_mode("full" if action == "on" else "organic", opts)
        return CliResult(0, f"coordinator mode set to: {action}\n{NOTE}\nApplies from the next session start (or /clear).", "")
    mode = read_delegation_mode(opts)
    try:
        stored = read_plugin_state("delegation", opts).get("mode") == mode
    except Exception:  # noqa: BLE001
        stored = False
    return CliResult(0, f"coordinator mode: {'on' if mode == 'full' else 'off'} ({'stored' if stored else 'default'})\n{NOTE}\navailable actions: {', '.join(ACTIONS)}", "")


def main() -> CliResult:
    return coordinator_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
