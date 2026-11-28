"""`python -m odd_claude.cli.status [--json] [--session <id>] [--data-dir <dir>]` (port of v9 cli/status.ts). Read-only; always exits 0."""
import os
import sys
from collections.abc import Mapping

from ..lib.js import js_stringify
from ..lib.status import StatusDeps, collect_status, render_status
from ..lib.system import CliResult, env_with_data_dir, flag_value, real_hook_events, run_main
from ..lib.version import plugin_version


def status_cli(argv: list[str], deps: StatusDeps) -> CliResult:
    report = collect_status(StatusDeps(plugin_version=deps.plugin_version, env=env_with_data_dir(argv, deps.env), hooks=deps.hooks, session_id=flag_value(argv, "--session")))
    return CliResult(0, js_stringify(report, 2) if "--json" in argv else render_status(report))


def main() -> CliResult:
    return status_cli(sys.argv[1:], StatusDeps(plugin_version=plugin_version(), env=os.environ, hooks=lambda: real_hook_events() or []))


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
