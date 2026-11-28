"""`python -m odd_claude.cli.retro [--json] [--session <id> --data-dir <dir> | --transcript <path>]` (port of v9 cli/retro.ts). Read-only, local only; always exits 0."""
import os
import sys
from collections.abc import Mapping

from ..lib.js import js_stringify
from ..lib.retro import collect_retro, render_retro, retro_json
from ..lib.state import StateOptions
from ..lib.stats import read_transcript_path
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main
from ..lib.transcript_path import valid_path

SCHEMA = "odd-claude.retro/v1"


def retro_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    as_json = "--json" in argv

    def note(n: str) -> CliResult:
        return CliResult(0, js_stringify({"schema": SCHEMA, "note": n}, 2) if as_json else n)

    try:
        explicit = flag_value(argv, "--transcript")
        if explicit is not None:
            if not valid_path(explicit):
                return note("Invalid transcript path (must be an absolute path ending in .jsonl); no retro to show.")
            path = explicit
        else:
            session = flag_value(argv, "--session")
            if session is None:
                return note("No session id or transcript (pass --session <id> --data-dir <dir>, or --transcript <path>); no retro to show.")
            path = read_transcript_path(session, StateOptions(env=env_with_data_dir(argv, env)))
            if path is None:
                return note("No transcript path recorded for this session yet (it is saved at the next prompt).")
        digest = collect_retro(path)
        if digest is None:
            return note("Transcript unreadable.")
        return CliResult(0, retro_json(digest) if as_json else render_retro(digest))
    except Exception:  # noqa: BLE001
        return note("Retro unavailable.")


def main() -> CliResult:
    return retro_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
