"""`python -m odd_claude.cli.codegraph_warm <cwd>` (port of v9 cli/codegraph-warm.ts): detached codegraph warm-up started by the SessionStart hook.
Hard time bound on the codegraph call; result logged to <data dir>/logs/hooks.log; always exits 0."""
import os
import sys

from ..lib.codegraph import INIT_TIMEOUT_MS, SYNC_TIMEOUT_MS, WarmupDeps, is_broad_directory, real_has_index, real_warmup_exec, run_warmup
from ..lib.codegraph_trust import is_trusted_project
from ..lib.lock import lock_path, release_lock
from ..lib.state import data_dir_from_env, log_error
from ..lib.system import CliResult, run_main


def main() -> CliResult:
    cwd = sys.argv[1] if len(sys.argv) > 1 else ""
    if not cwd:
        return CliResult()
    try:
        run_warmup(cwd, WarmupDeps(env=os.environ, has_index=real_has_index, is_trusted=lambda c: is_trusted_project(c, os.environ),
                                   is_broad_dir=lambda c: is_broad_directory(c, os.path.expanduser("~")), exec=real_warmup_exec,
                                   log=lambda m: log_error(m), timeout_ms=SYNC_TIMEOUT_MS, init_timeout_ms=INIT_TIMEOUT_MS))
    finally:
        release_lock(lock_path(data_dir_from_env(os.environ), "warm", cwd), os.getpid())
    return CliResult()


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
