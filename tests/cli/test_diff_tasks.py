"""Differential: `python -m odd_claude.cli.tasks` against `node dist/cli/tasks.js` (exit code, stdout, stderr) on the same repositories and argv."""
import os
from pathlib import Path

import pytest

from cli.clikit import assert_same, base_env, needs_v9_cli
from cli.test_tasks import OPEN, doc, fixture

pytestmark = needs_v9_cli


def test_tasks_cli_matches_v9_on_a_repository_with_findings(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    root = fixture(base, {"gone.md": doc("feat/gone", OPEN), "merged.md": doc("feat/merged", OPEN), "ok.md": doc("feat/live", OPEN), "d.md": doc("feat/live", "- T1 | S1 | worker | done — shipped", "- L1: nothing"), "b.md": "# Bare\nBranch: `feat/live`.\n"})
    for argv in (["--cwd", root], ["--json", "--cwd", root]):
        assert_same("tasks", argv, base_env(base), mask=str(base))
    assert_same("tasks", [], base_env(base), cwd=root, mask=str(base))
    assert_same("tasks", ["--json"], base_env(base), cwd=root, mask=str(base))


def test_tasks_cli_matches_v9_on_a_healthy_repository_and_without_one(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    root = fixture(base, {"ok.md": doc("feat/live", OPEN)})
    assert_same("tasks", ["--cwd", root], base_env(base), mask=str(base))
    plain = base / "plain"
    plain.mkdir()
    for argv in (["--cwd", str(plain)], ["--json", "--cwd", str(plain)], ["--cwd", str(base / "missing")], ["--cwd"], ["--json", "--cwd", ""]):
        assert_same("tasks", argv, base_env(base), mask=str(base))
