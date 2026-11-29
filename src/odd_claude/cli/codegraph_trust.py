"""`python -m odd_claude.cli.codegraph_trust [--action trust|untrust|list] [--cwd <dir>] [--data-dir <dir>]` (port of v9 cli/codegraph-trust.ts).
Explicit user opt-in for the SessionStart codegraph warm-up of one project (default cwd: current dir). Exit codes: 0 ok; 1 invalid action; 2 usage error / no data dir."""
import os
import sys
from collections.abc import Mapping

from ..lib.codegraph_trust import list_trusted_projects, trust_project, untrust_project
from ..lib.js import js_stringify
from ..lib.state import StateOptions
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main

USAGE = "usage: odd-claude codegraph-trust [--action trust|untrust|list] [--cwd <dir>] [--data-dir <dir>]"
ACTIONS = ["trust", "untrust", "list"]


def _usage_error(message: str) -> CliResult:
    return CliResult(2, "", f"error: usage: {message}\n{USAGE}")


def codegraph_trust_cli(argv: list[str], env: Mapping[str, str | None] | None = None, default_cwd: str | None = None) -> CliResult:
    env = os.environ if env is None else env
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--action", "--cwd", "--data-dir"):
            v = argv[i + 1] if i + 1 < len(argv) else None
            if v is None or v == "" or v.startswith("--"):
                return _usage_error(f"{a} needs a value")
            i += 1
        else:
            return _usage_error(f"unknown argument {a}")
        i += 1
    action = flag_value(argv, "--action") or "list"
    if action not in ACTIONS:
        return CliResult(1, "", f"error: invalid action {js_stringify(action)}; available actions: {', '.join(ACTIONS)}")
    opts = StateOptions(env=env_with_data_dir(argv, env))
    cwd = flag_value(argv, "--cwd") or (os.getcwd() if default_cwd is None else default_cwd)
    if action == "list":
        projects = list_trusted_projects(opts)
        return CliResult(0, "no trusted projects" if not projects else "\n".join(projects), "")
    if action == "trust":
        trust_project(cwd, opts)
        return CliResult(0, f"trusted: {cwd}\nSessionStart will run `codegraph sync` here when a .codegraph index exists.", "")
    untrust_project(cwd, opts)
    return CliResult(0, f"untrusted: {cwd}", "")


def main() -> CliResult:
    return codegraph_trust_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
