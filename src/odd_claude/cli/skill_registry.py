"""`python -m odd_claude.cli.skill_registry [--cwd <dir>] [--force]` (port of v9 cli/skill-registry.ts): refresh of <cwd>/.atl/skill-registry.md.
Without --force the Git-tracked guard and the opt-out apply (same as the hook). Exit codes: 0 written/unchanged; 1 skipped; 2 usage error."""
import os
import sys
from collections.abc import Mapping

from ..lib.lock import lock_path, release_lock
from ..lib.skill_registry import RefreshDeps, real_git_tracked, real_plugin_roots, refresh_registry
from ..lib.state import data_dir_from_env
from ..lib.system import CliResult, flag_value, run_main

USAGE = "usage: odd-claude skill-registry [--cwd <dir>] [--force]"


def skill_registry_cli(argv: list[str], home: str, plugins: list, env: Mapping[str, str | None], git_tracked, cwd: str | None = None) -> CliResult:
    i = 0
    while i < len(argv):
        if argv[i] == "--cwd":
            v = argv[i + 1] if i + 1 < len(argv) else None
            if v is None or v == "" or v.startswith("--"):
                return CliResult(2, "", f"error: usage: --cwd needs a value\n{USAGE}")
            i += 1
        elif argv[i] != "--force":
            return CliResult(2, "", f"error: usage: unknown argument {argv[i]}\n{USAGE}")
        i += 1
    where = flag_value(argv, "--cwd") or cwd or os.getcwd()
    r = refresh_registry(RefreshDeps(cwd=where, home=home, plugins=plugins, env=env, git_tracked=git_tracked, force="--force" in argv))
    if r.status == "skipped":
        return CliResult(1, "", f"skill registry skipped: {r.reason}{f' ({r.warning})' if r.warning else ''}")
    noun = f"{r.skill_count} skill{'' if r.skill_count == 1 else 's'}"
    return CliResult(0, f"skill registry: {noun} written to {r.registry_path}" if r.status == "written" else f"skill registry: {noun} unchanged in {r.registry_path}", "")


def main() -> CliResult:
    home = os.path.expanduser("~")
    argv = sys.argv[1:]
    res = skill_registry_cli(argv, home, real_plugin_roots(os.environ, home), os.environ, real_git_tracked)
    # Detached SessionStart refreshes hold an in-flight lock (see lib/session_integrations); free it when done.
    release_lock(lock_path(data_dir_from_env(os.environ), "registry", flag_value(argv, "--cwd") or os.getcwd()), os.getpid())
    return res


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
