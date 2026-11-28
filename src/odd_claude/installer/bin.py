"""Plain entry (no TUI): `python -m odd_claude.installer <command> [flags]` (port of v9 installer/bin.ts)."""
import os
import sys
from importlib import metadata

from ..lib.version import plugin_version
from .cli import CliIo, run_cli
from .mcp import default_runner


def _version() -> str:
    try:
        return plugin_version()
    except Exception:  # noqa: BLE001
        try:
            return metadata.version("odd-claude")  # an installed wheel has no pyproject.toml next to it
        except metadata.PackageNotFoundError:
            return "unknown"


def _write(stream):
    def write(s: str) -> None:
        stream.write(s)
        stream.flush()

    return write


def main(argv: list[str] | None = None) -> int:
    return run_cli(sys.argv[1:] if argv is None else argv, CliIo(
        env=dict(os.environ), homedir=os.path.expanduser("~"), runner=default_runner, stdout=_write(sys.stdout), stderr=_write(sys.stderr),
        is_tty=sys.stdin.isatty() and sys.stdout.isatty(), version=_version(),
    ))
