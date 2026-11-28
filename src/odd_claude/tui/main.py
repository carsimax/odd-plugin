"""Single entry of the interactive installer (port of tui/src/main.tsx): `odd-claude` with no command, or flags only, on a terminal opens the TUI; the CLI front end
(`run_cli`) handles everything else, including `--help`, `--version` and usage errors."""
import os
import sys

from ..installer.args import ParsedArgs, extras_from_args, selection_from_args
from ..installer.bin import _version, _write
from ..installer.cli import CliIo, run_cli
from ..installer.mcp import default_runner
from ..lib.setup_fs import error_message


def start_tui(args: ParsedArgs, io: CliIo) -> int:
    from .app import OddApp
    from .services import create_services

    try:
        initial = {"selection": selection_from_args(args), "extras": extras_from_args(args)}
    except ValueError as err:
        io.stderr(f"odd-claude: {error_message(err)}\n")
        return 2
    app = OddApp(create_services(io, args), initial)
    app.run()
    return app.return_code or 0


def main(argv: list[str] | None = None) -> int:
    return run_cli(sys.argv[1:] if argv is None else argv, CliIo(
        env=dict(os.environ), homedir=os.path.expanduser("~"), runner=default_runner, stdout=_write(sys.stdout), stderr=_write(sys.stderr),
        is_tty=sys.stdin.isatty() and sys.stdout.isatty(), version=_version(), start_tui=start_tui,
    ))
