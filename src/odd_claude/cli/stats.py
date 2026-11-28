"""`python -m odd_claude.cli.stats [--json] [--session <id>] [--data-dir <dir>]` (port of v9 cli/stats.ts). Read-only, local only; always exits 0."""
import os
import sys
from collections.abc import Mapping

from ..lib.state import StateOptions
from ..lib.stats import StatsView, collect_transcript_stats, read_exploration, read_transcript_path, render_stats, stats_json
from ..lib.subagents import read_subagents
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main


def stats_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    try:
        session = flag_value(argv, "--session")
        if session is None or session == "":
            return CliResult(0, "No session id (pass --session <id>); no stats to show.")
        opts = StateOptions(env=env_with_data_dir(argv, env))
        path = read_transcript_path(session, opts)
        transcript = None if path is None else collect_transcript_stats(path)
        note = "No transcript path recorded for this session yet (it is saved at the next prompt)." if path is None else "Transcript unreadable." if transcript is None else None
        view = StatsView(transcript=transcript, subagents=read_subagents(session, opts), exploration=read_exploration(session, opts), note=note)
        return CliResult(0, stats_json(session, view) if "--json" in argv else render_stats(view))
    except Exception:  # noqa: BLE001
        return CliResult(0, "Stats unavailable.")


def main() -> CliResult:
    return stats_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
