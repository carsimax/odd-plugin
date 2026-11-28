"""Port of v9 hooks/session-end.spec.ts (7 `test(` calls)."""
import json
from pathlib import Path

from hooks.hookkit import hook, log_text, status_of

TITLE_CLEAR = "\x1b]0;\x07"


def end(inp, data, raw=None):
    return hook("SessionEnd", inp, data, raw=raw)


def test_prints_the_resume_hint_and_also_logs_it_for_headless_runs(tmp_path):
    r = end({"session_id": "abc-1_X", "reason": "logout"}, tmp_path)
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"terminalSequence": TITLE_CLEAR, "systemMessage": "odd-claude: resume this session with `claude --resume abc-1_X`"}
    assert "SessionEnd: resume with: claude --resume abc-1_X" in log_text(tmp_path)


def test_reason_clear_prints_only_the_title_reset_and_logs_no_hint(tmp_path):
    r = end({"session_id": "s1", "reason": "clear"}, tmp_path)
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"terminalSequence": TITLE_CLEAR}
    assert "resume with" not in log_text(tmp_path)


def test_removes_the_session_scratch_with_its_contents_and_leaves_other_sessions_untouched(tmp_path):
    (tmp_path / "scratch" / "s1" / "sub").mkdir(parents=True)
    (tmp_path / "scratch" / "s2").mkdir(parents=True)
    end({"session_id": "s1"}, tmp_path)
    assert not (tmp_path / "scratch" / "s1").exists()
    assert (tmp_path / "scratch" / "s2").exists()


def test_marks_the_status_file_ended_even_when_no_session_start_ran(tmp_path):
    end({"session_id": "s9", "cwd": "/w/p"}, tmp_path)
    assert status_of(tmp_path, "s9")["state"] == "ended"


def test_without_a_session_id_only_clears_the_title_no_hint_no_status_no_log(tmp_path):
    for inp in ({}, {"reason": "other"}, {"session_id": 7}):
        r = end(inp, tmp_path)
        assert r.exit_code == 0
        assert json.loads(r.stdout) == {"terminalSequence": TITLE_CLEAR}
    assert not (tmp_path / "status").exists()
    assert "resume with" not in log_text(tmp_path)


def test_unsafe_session_id_prints_no_hint_and_removes_no_scratch_outside_its_own(tmp_path):
    (tmp_path / "scratch" / "keep").mkdir(parents=True)
    for sid in ("../keep", "a b", "x" * 129, "ok\n"):
        r = end({"session_id": sid}, tmp_path)
        assert r.exit_code == 0
        assert json.loads(r.stdout) == {"terminalSequence": TITLE_CLEAR}
    assert (tmp_path / "scratch" / "keep").exists()
    assert "resume with" not in log_text(tmp_path)


def test_empty_or_malformed_stdin_exits_0(tmp_path):
    bad = end(None, tmp_path, raw="{bad")
    assert (bad.exit_code, bad.stdout) == (0, "")
    empty = end(None, tmp_path, raw="")
    assert empty.exit_code == 0
    assert json.loads(empty.stdout) == {"terminalSequence": TITLE_CLEAR}
