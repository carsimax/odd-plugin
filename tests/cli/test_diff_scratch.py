"""Differential: `python -m odd_claude.cli.scratch` against `node dist/cli/scratch.js` (exit code, stdout, stderr)."""
import os

import pytest
from odd_claude.lib.scratch import create_session_scratch
from odd_claude.lib.state import StateOptions

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli


@pytest.fixture
def world(tmp_path):
    data = tmp_path / "data"
    p = create_session_scratch("s1", StateOptions(data_dir=str(data)))
    (open(f"{p}/a.txt", "w")).write("abc")
    os.mkdir(f"{p}/sub")
    create_session_scratch("empty", StateOptions(data_dir=str(data)))
    for name, size in (("k", 1024), ("tie", 1280), ("mib", 1024 * 1024 + 52429), ("gib", 3 * 1024 * 1024 * 1024 // 1024)):
        q = create_session_scratch(name, StateOptions(data_dir=str(data)))
        (open(f"{q}/f", "wb")).write(b"x" * size)
    return tmp_path, data


@pytest.mark.parametrize("session", ["s1", "empty", "k", "tie", "mib", "gib", "never"])
def test_session_matches_v9(world, session):
    base, data = world
    assert_same("scratch", ["--session", session, "--data-dir", str(data)], base_env(base), mask=str(base))


@pytest.mark.parametrize("argv", [[], ["--session"], ["--session", ""], ["--bogus"], ["--help"]], ids=lambda a: " ".join(a) or "no-args")
def test_no_session_and_odd_flags_match_v9(world, argv):
    base, data = world
    assert_same("scratch", [*argv, "--data-dir", str(data)], base_env(base), mask=str(base))


def test_data_dir_through_the_environment_matches_v9(world):
    base, data = world
    assert_same("scratch", ["--session", "s1"], {**base_env(base), "ODD_CLAUDE_DATA": str(data)}, mask=str(base))
