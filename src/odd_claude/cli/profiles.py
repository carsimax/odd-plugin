"""`python -m odd_claude.cli.profiles [list|show|use <name>|set <role> <model> [effort]|clear] [--data-dir <dir>]` (port of v9 cli/profiles.ts).
Every argument is validated against a whitelist (lib/profiles). Exit codes: 0 ok; 1 invalid value; 2 usage / no data dir."""
import os
import re
import sys
from collections.abc import Mapping

from ..lib.js import js_stringify, utf16_head
from ..lib.profiles import clear_profile, read_profile, render_preset_list, render_profiles, set_role, use_profile
from ..lib.state import StateOptions
from ..lib.system import CliResult, env_with_data_dir, run_main

USAGE = "usage: odd-claude profiles [list|show|use <name>|set <role> <model> [effort]|clear] [--data-dir <dir>]"
APPLIES = "Applies from the next session start (or /clear) for the orchestrator (the SessionStart context line carries the profile)."


def _usage(m: str) -> CliResult:
    return CliResult(2, "", f"error: {m}\n{USAGE}")


def profiles_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    pos: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--data-dir":
            v = argv[i + 1] if i + 1 < len(argv) else None
            if v is None or v == "" or v.startswith("--"):
                return _usage("--data-dir needs a value")
            i += 1
        elif a.startswith("--"):
            return _usage(f"unknown argument {a}")
        else:
            pos.append(a)
        i += 1
    opts = StateOptions(env=env_with_data_dir(argv, env))
    cmd, rest = (pos[0], pos[1:]) if pos else ("list", [])
    if cmd in ("list", "show"):
        if rest:
            return _usage(f"{cmd} takes no arguments")
        p = read_profile(opts)
        return CliResult(0, render_preset_list(p.active) if cmd == "list" else render_profiles(p), "")
    if cmd not in ("use", "set", "clear"):
        cut = utf16_head(js_stringify(cmd), 40)
        return _usage(f"unknown command {re.sub('[\\ud800-\\udfff]', chr(0xFFFD), cut)}")  # a cut astral char: node writes the lone surrogate as U+FFFD
    if cmd == "use" and len(rest) != 1:
        return _usage("use needs exactly one profile name")
    if cmd == "set" and not 2 <= len(rest) <= 3:
        return _usage("set needs <role> <model> [effort]")
    if cmd == "clear" and rest:
        return _usage("clear takes no arguments")
    try:
        if cmd == "use":
            p = use_profile(rest[0], opts)
            return CliResult(0, f"profile set to: {p.active}\n{render_profiles(p)}\n{APPLIES}", "")
        if cmd == "set":
            p = set_role(rest[0], rest[1], rest[2] if len(rest) > 2 else None, opts)
            return CliResult(0, f"role updated\n{render_profiles(p)}\n{APPLIES}", "")
        clear_profile(opts)
        return CliResult(0, f"profile cleared: back to the default profile\n{render_profiles(read_profile(opts))}", "")
    except Exception as err:  # noqa: BLE001
        return CliResult(1, "", f"error: {err}")


def main() -> CliResult:
    return profiles_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
