"""Differential (regression probe): CLI argv edge cases of `tasks`, `stats` and `retro`, v9 against Python (exit code, stdout, stderr), sandboxed."""
import os
from pathlib import Path

import pytest

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli


@pytest.mark.parametrize("name,argv", [("tasks", ["--cwd"]), ("stats", ["--session", ""]), ("retro", ["--bogus"]), ("tasks", ["--bogus"])])
def test_cli_edge_argv_matches_v9(tmp_path, name, argv):
    base = Path(os.path.realpath(tmp_path))
    (base / "work").mkdir()
    assert_same(name, argv, base_env(base), cwd=base / "work", mask=str(base))
