"""Argv edge cases of `tasks`, `stats` and `retro` (exit code, stdout, stderr), sandboxed; fixed expected output."""
import os
from pathlib import Path

import pytest

from cli.clikit import base_env, run_py

NO_TASKS = "No odd/tasks directory in a git repository; nothing to lint.\n"
NO_SESSION = "No session id (pass --session <id>); no stats to show."
NO_RETRO = "No session id or transcript (pass --session <id> --data-dir <dir>, or --transcript <path>); no retro to show.\n"


@pytest.mark.parametrize("name,argv,out", [("tasks", ["--cwd"], NO_TASKS), ("stats", ["--session", ""], NO_SESSION + "\n"), ("retro", ["--bogus"], NO_RETRO), ("tasks", ["--bogus"], NO_TASKS)])
def test_cli_edge_argv_exits_0_with_the_empty_state_message(tmp_path, name, argv, out):
    base = Path(os.path.realpath(tmp_path))
    (base / "work").mkdir()
    r = run_py(name, argv, base_env(base), cwd=base / "work")
    assert (r.returncode, r.stdout, r.stderr) == (0, out, "")
