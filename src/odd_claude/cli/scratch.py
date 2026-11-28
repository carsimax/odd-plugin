"""`python -m odd_claude.cli.scratch [--session <id>] [--data-dir <dir>]` (port of v9 cli/scratch.ts). Read-only: shows this session's scratch dir. Always exits 0."""
import os
import sys
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from ..lib.scratch import list_scratch, scratch_dir
from ..lib.state import StateOptions
from ..lib.system import CliResult, env_with_data_dir, flag_value, run_main


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    units = ["KiB", "MiB", "GiB"]
    v, u = n / 1024, 0
    while v >= 1024 and u < len(units) - 1:
        v /= 1024
        u += 1
    # JS toFixed(1) rounds the exact value half up; Python's format rounds half to even
    return f"{Decimal(v).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)} {units[u]}"


def scratch_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    session = flag_value(argv, "--session")
    merged = env_with_data_dir(argv, env)
    if not session:
        return CliResult(0, "odd-claude scratch: no session available (run it inside a Claude Code session).")
    d = scratch_dir(session, StateOptions(env=merged))
    listing = list_scratch(d)
    if not listing.exists:
        return CliResult(0, f"odd-claude scratch: {d}\n(not created yet or already removed)")
    lines = [f"odd-claude scratch: {d}", f"size: {_format_size(listing.bytes)}; entries: {len(listing.entries)}",
             *([f"  {e}" for e in listing.entries] or ["  (empty)"]), "removed when the session ends"]
    return CliResult(0, "\n".join(lines))


def main() -> CliResult:
    return scratch_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
