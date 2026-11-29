"""`python -m odd_claude.cli.background_subagents [--action enable|disable|status] [--data-dir <dir>]` (port of v9 cli/background-subagents.ts).
Without --action (or `status`): prints the effective policy (read-only). Exit codes: 0 ok; 1 invalid action; 2 usage error / no data dir."""
import os
import sys
from collections.abc import Mapping

from ..lib.background_subagents import resolve_background_subagents, write_background_subagents
from ..lib.js import js_stringify
from ..lib.state import StateOptions
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main

USAGE = "usage: odd-claude background-subagents [--action enable|disable|status] [--data-dir <dir>]"
ACTIONS = ["enable", "disable", "status"]


def _usage_error(message: str) -> CliResult:
    return CliResult(2, "", f"error: usage: {message}\n{USAGE}")


def background_subagents_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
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
        policy = write_background_subagents("on" if action == "enable" else "off", opts)
        return CliResult(0, f"background subagents set to: {policy}\nApplies from the next session start (or /clear).", "")
    r = resolve_background_subagents(opts)
    note = " (stored state is malformed: failing closed to off; run enable or disable to repair)" if r.malformed else ""
    return CliResult(0, f"background subagents: {r.policy} ({r.source}){note}\navailable actions: enable, disable, status", "")


def main() -> CliResult:
    return background_subagents_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
