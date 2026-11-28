"""`python -m odd_claude.cli.tasks [--json] [--cwd <dir>]` (port of v9 cli/tasks.ts): read-only lint of `<git root>/odd/tasks/*.md`; always exits 0."""
import os
import sys

from ..lib.feature_doc import TASKS_LINT_SCHEMA, ExecFn, lint_feature_docs, render_tasks_lint, tasks_lint_json
from ..lib.js import js_stringify
from ..lib.system import CliResult, flag_value, real_exec, run_main


def tasks_cli(argv: list[str], exec: ExecFn = real_exec, default_cwd: str | None = None) -> CliResult:
    as_json = "--json" in argv

    def note(n: str) -> CliResult:
        return CliResult(0, js_stringify({"schema": TASKS_LINT_SCHEMA, "note": n}, 2) if as_json else n)

    try:
        cwd = flag_value(argv, "--cwd")
        lint = lint_feature_docs(cwd if cwd is not None else (default_cwd if default_cwd is not None else os.getcwd()), exec)
        if lint is None:
            return note("No odd/tasks directory in a git repository; nothing to lint.")
        return CliResult(0, tasks_lint_json(lint) if as_json else render_tasks_lint(lint))
    except Exception:  # noqa: BLE001
        return note("Tasks lint unavailable.")


def main() -> CliResult:
    return tasks_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
