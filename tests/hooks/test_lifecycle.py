"""Port of v9 hooks/lifecycle.spec.ts (10 `test(` calls): SessionStart, UserPromptSubmit, Stop, SessionEnd and StopFailure effects."""
import json
import re
import time

from hooks.hookkit import SILENT, hook, log_text, pair, status_of


def test_session_start_creates_the_scratch_injects_its_path_sets_the_title_and_writes_the_status(tmp_path):
    r = hook("SessionStart", {"session_id": "s1", "cwd": "/work/my-proj", "source": "startup"}, tmp_path)
    out = json.loads(r.stdout)
    scratch = tmp_path / "scratch" / "s1"
    assert scratch.exists()
    assert str(scratch) in out["hookSpecificOutput"]["additionalContext"]
    assert out["terminalSequence"] == "\x1b]0;odd-claude · my-proj\x07"
    assert status_of(tmp_path, "s1")["state"] == "idle"
    assert status_of(tmp_path, "s1")["cwd"] == "/work/my-proj"


def test_session_start_sweeps_stale_tombstones_and_keeps_fresh_ones(tmp_path):
    root = tmp_path / "scratch"
    root.mkdir()
    stale = root / ".rm-1-1000-old"
    fresh = root / f".rm-1-{int(time.time() * 1000)}-new"
    stale.mkdir()
    fresh.mkdir()
    hook("SessionStart", {"session_id": "s1", "cwd": "/w/p", "source": "startup"}, tmp_path)
    assert not stale.exists()
    assert fresh.exists()


def test_session_start_without_a_data_dir_env_or_session_id_still_injects_the_context(tmp_path):
    from odd_claude.hooks.run import run_hook
    from odd_claude.lib.state import StateOptions

    env = {"CLAUDE_PLUGIN_ROOT": "/r/odd", "ODD_CLAUDE_HOME": str(tmp_path), "ODD_CLAUDE_NO_SKILL_REGISTRY": "1", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}
    r = run_hook("SessionStart", json.dumps({"cwd": "/w/p"}), StateOptions(env=env))
    ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "Coordinator mode: OFF" in ctx
    assert "Session scratch" not in ctx


def test_user_prompt_submit_marks_the_status_working_and_keeps_the_language_anchor(tmp_path):
    r = hook("UserPromptSubmit", {"session_id": "s1", "cwd": "/w/p", "prompt": "hola, qué tal"}, tmp_path)
    assert '"hola, qué tal"' in json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    assert status_of(tmp_path, "s1")["state"] == "working"


def test_stop_writes_idle_and_its_output_is_always_empty(tmp_path):
    assert pair(hook("Stop", {"session_id": "s1", "cwd": "/w/p", "stop_hook_active": False}, tmp_path)) == SILENT
    assert status_of(tmp_path, "s1")["state"] == "idle"
    assert pair(hook("Stop", {}, tmp_path)) == SILENT


def test_session_end_removes_only_its_scratch_marks_ended_clears_the_title_and_prints_the_resume_hint(tmp_path):
    hook("SessionStart", {"session_id": "s1", "cwd": "/w/p"}, tmp_path)
    hook("SessionStart", {"session_id": "s2", "cwd": "/w/q"}, tmp_path)
    r = hook("SessionEnd", {"session_id": "s1", "cwd": "/w/p", "reason": "prompt_input_exit"}, tmp_path)
    assert not (tmp_path / "scratch" / "s1").exists()
    assert (tmp_path / "scratch" / "s2").exists()
    assert status_of(tmp_path, "s1")["state"] == "ended"
    out = json.loads(r.stdout)
    assert out["terminalSequence"] == "\x1b]0;\x07"
    assert re.search(r"claude --resume s1", out["systemMessage"])
    assert sorted(out) == ["systemMessage", "terminalSequence"]


def test_session_end_for_clear_prints_no_resume_hint_but_still_cleans_up(tmp_path):
    hook("SessionStart", {"session_id": "s1"}, tmp_path)
    out = json.loads(hook("SessionEnd", {"session_id": "s1", "reason": "clear"}, tmp_path).stdout)
    assert "systemMessage" not in out
    assert not (tmp_path / "scratch" / "s1").exists()


def test_stop_failure_is_silent_logs_the_classification_and_arms_one_advisory_for_the_next_prompt(tmp_path):
    r = hook("StopFailure", {"session_id": "s1", "error": "rate_limit", "error_details": "429"}, tmp_path)
    assert pair(r) == SILENT
    assert "StopFailure: rate_limit" in log_text(tmp_path)
    p = json.loads(hook("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"}, tmp_path).stdout)["hookSpecificOutput"]["additionalContext"]
    assert "--fallback-model" in p
    again = json.loads(hook("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"}, tmp_path).stdout)["hookSpecificOutput"]["additionalContext"]
    assert "--fallback-model" not in again


def test_stop_failure_for_a_non_recoverable_error_arms_nothing(tmp_path):
    hook("StopFailure", {"session_id": "s1", "error": "invalid_request"}, tmp_path)
    assert "fallback-model" not in hook("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"}, tmp_path).stdout


def test_hook_failures_never_produce_output_or_a_non_zero_exit(tmp_path):
    (tmp_path / "status").write_text("not a dir")
    for e in ("Stop", "StopFailure", "SessionEnd"):
        r = hook(e, {"session_id": "s1"}, tmp_path)
        assert r.exit_code == 0
        assert not re.search(r"block|continue", r.stdout)
