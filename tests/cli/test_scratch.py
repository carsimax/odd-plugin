"""Port of v9 cli/scratch.spec.ts (2 `test(` calls) plus the size formatting."""
import re

from odd_claude.cli.scratch import scratch_cli
from odd_claude.lib.scratch import create_session_scratch
from odd_claude.lib.state import StateOptions


def test_shows_the_session_dir_its_entries_and_size_read_only_exit_0(tmp_path):
    p = create_session_scratch("s1", StateOptions(data_dir=str(tmp_path)))
    (open(f"{p}/a.txt", "w")).write("abc")
    r = scratch_cli(["--session", "s1", "--data-dir", str(tmp_path)])
    assert r.exit_code == 0
    assert p in r.stdout and "a.txt" in r.stdout and "3 B" in r.stdout and "removed when the session ends" in r.stdout


def test_without_a_session_explains_and_exits_0():
    r = scratch_cli([], {})
    assert r.exit_code == 0 and re.search("no session", r.stdout, re.I)


def test_size_rounds_half_up_like_js_to_fixed(tmp_path):
    p = create_session_scratch("s1", StateOptions(data_dir=str(tmp_path)))
    (open(f"{p}/big", "wb")).write(b"x" * 1280)  # 1.25 KiB: JS toFixed(1) gives 1.3
    assert "size: 1.3 KiB; entries: 1" in scratch_cli(["--session", "s1", "--data-dir", str(tmp_path)]).stdout
