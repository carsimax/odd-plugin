"""Port of v9 hooks/stop.spec.ts (13 `test(` calls): the Stop block and silence rules against real temp git repos."""
import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest
from odd_claude.hooks.run import RunResult
from odd_claude.lib.lock import LockOptions, acquire_lock
from odd_claude.lib.root import module_root
from odd_claude.lib.state import StateOptions, session_state_path
from odd_claude.review.ack import acknowledge_approved
from odd_claude.review.consent import REVIEW_TOOL_NAMES, record_decline
from odd_claude.review.start import start_review
from odd_claude.review.status import review_status
from odd_claude.review.store import store_root_for

from hooks.hookkit import SILENT, git, hook, log_text, pair
from hooks.stopkit import PKG_DEP, Fx, idle_status


@pytest.fixture
def fx(tmp_path):
    return Fx(tmp_path)


def make(tmp_path, name, dirty):
    d = tmp_path / name
    d.mkdir()
    return Fx(d, dirty)


def test_rdd_on_by_default_a_due_candidate_blocks_once_without_any_recorded_choice(fx):
    assert json.loads(fx.stop().stdout)["decision"] == "block"


def test_a_recorded_rdd_off_wins_over_the_default_a_due_candidate_never_blocks_and_the_output_is_empty(fx):
    fx.mode("disable")
    assert pair(fx.stop()) == SILENT


def test_rdd_on_and_a_high_risk_candidate_is_due_one_block_once_per_session_and_candidate(fx):
    fx.on()
    identity = review_status(str(fx.repo))["target_identity"]
    r = fx.stop()
    assert r.exit_code == 0
    out = json.loads(r.stdout)
    assert sorted(out) == ["decision", "reason"]
    assert out["decision"] == "block"
    reason = out["reason"]
    assert identity in reason
    assert re.search(r"status", reason, re.I)
    assert "review_status" in reason and "review_start" in reason
    assert "--consent=relay" not in reason
    assert "odd-claude review-mode disable (user-wide)" in reason
    assert "<plugin>" not in reason
    assert "node " not in reason and ".js" not in reason
    assert "--scope clone --cwd" in reason
    assert not re.search(r"provisional", reason, re.I)
    for t in re.findall(r"\breview_[a-z_]+\b", reason.replace("mcp__odd-review__", "")):
        assert t in REVIEW_TOOL_NAMES, t
    assert "relay it to the human losslessly and never answer it on the human's behalf" in reason
    assert "`## Log`" not in reason and "standing consent" not in reason
    assert 'session option of that question ("granted_session")' in reason
    assert "never runs review start itself" in reason
    assert "once per session and candidate" in reason
    assert "until the RDD mode changes" not in reason and "review_session_permission" in reason
    assert pair(fx.stop()) == SILENT  # same session, same candidate
    assert json.loads(fx.stop("s2").stdout)["decision"] == "block"  # another session reminds again
    (fx.repo / "package.json").write_text('{"name":"x","dependencies":{"left-pad":"2.0.0"}}\n')
    assert json.loads(fx.stop().stdout)["decision"] == "block"  # a different candidate reminds again, then stays silent
    assert pair(fx.stop()) == SILENT


def test_the_hook_only_reads_it_creates_no_review_authority_and_never_starts_a_review(fx):
    fx.on()
    plugin = Path(fx.common_dir) / "odd-plugin"
    before = sorted(os.listdir(plugin)) if plugin.exists() else []
    assert json.loads(fx.stop().stdout)["decision"] == "block"
    assert (sorted(os.listdir(plugin)) if plugin.exists() else []) == before
    assert not os.path.exists(store_root_for(fx.common_dir))


def test_silent_when_the_candidate_is_not_due_absent_or_stop_hook_active(tmp_path):
    low, none, active = make(tmp_path, "low", "low"), make(tmp_path, "none", "none"), make(tmp_path, "active", "high")
    for f in (low, none, active):
        f.on()
    assert pair(low.stop()) == SILENT
    assert pair(none.stop()) == SILENT
    assert pair(active.stop("s1", stop_hook_active=True)) == SILENT
    assert pair(hook("Stop", {"session_id": "s1", "cwd": str(active.dir / "elsewhere")}, active.data)) == SILENT
    assert pair(hook("Stop", {"session_id": "s1"}, active.data)) == SILENT
    assert pair(hook("Stop", {"cwd": str(active.repo)}, active.data)) == SILENT


def test_silent_when_this_clone_disabled_rdd_even_with_the_global_switch_on(fx):
    fx.on()
    fx.mode("disable", "clone")
    assert pair(fx.stop()) == SILENT
    fx.mode("enable", "clone")
    assert json.loads(fx.stop().stdout)["decision"] == "block"


def test_silent_when_the_exact_candidate_was_declined(fx):
    fx.on()
    identity = review_status(str(fx.repo))["target_identity"]
    record_decline(fx.common_dir, {"target_identity": identity, "projection": "workspace", "risk_level": "high", "declined_at": "2026-01-01T00:00:00.000Z"})
    assert pair(fx.stop()) == SILENT


def test_silent_when_the_candidate_was_consumed_or_is_already_under_review(tmp_path):
    f, g = make(tmp_path, "f", "high"), make(tmp_path, "g", "high")
    f.on()
    g.on()
    low = lambda snapshot, repository: {"level": "low", "reasons": [{"code": "non_executable_only"}], "evidence": []}  # noqa: E731
    started = start_review({"cwd": str(f.repo), "target": {"kind": "current-changes"}, "consent": "granted", "riskAssessor": low})
    assert started["status"] == "started"
    ack = started["result"]["acknowledgement"]
    acknowledge_approved(f.common_dir, {"lineage": ack["lineage_id"], "target": ack["target_identity"], "expectedRevision": ack["expected_revision"], "token": ack["token"]})
    assert pair(f.stop()) == SILENT
    high = lambda snapshot, repository: {"level": "high", "reasons": [{"code": "shell_source", "signal": "shell_process", "path": "package.json"}], "evidence": ["x"]}  # noqa: E731
    live = start_review({"cwd": str(g.repo), "target": {"kind": "current-changes"}, "consent": "granted", "riskAssessor": high})
    assert live["status"] == "started"
    assert pair(g.stop()) == SILENT


def test_a_committed_candidate_clean_workspace_commits_ahead_of_upstream_is_due_and_blocks_once(tmp_path):
    f = make(tmp_path, "c", "none")
    f.with_origin()
    f.on()
    assert pair(f.stop()) == SILENT  # level with upstream: nothing to review
    (f.repo / "package.json").write_text(PKG_DEP)
    git(f.repo, "commit", "-q", "-am", "deps")
    r = f.stop()
    assert json.loads(r.stdout)["decision"] == "block"
    assert re.search(r"base-ref [0-9a-f]{40}", json.loads(r.stdout)["reason"])
    assert pair(f.stop()) == SILENT
    git(f.repo, "reset", "-q", "--hard", "HEAD~1")  # a committed low-risk change is not due
    (f.repo / "README.md").write_text("# t\n\ndocs\n")
    git(f.repo, "commit", "-q", "-am", "docs")
    assert pair(f.stop("s9")) == SILENT


def test_stop_keeps_recording_the_idle_status_with_rdd_on_or_off(fx):
    fx.stop("sess-idle")
    fx.on()
    fx.stop("sess-idle2")
    for sid in ("sess-idle", "sess-idle2"):
        assert idle_status(fx.data, sid) == "idle"


def test_session_lock_held_by_a_live_pid_stop_is_silent_exits_0_and_returns_in_under_5_s(fx):
    holder = subprocess.Popen(["sleep", "30"])
    try:
        fx.on()
        lock = f"{session_state_path('held', StateOptions(data_dir=str(fx.data)))}.lock"
        os.makedirs(fx.data / "sessions", exist_ok=True)
        assert acquire_lock(lock, holder.pid, LockOptions(stale_ms=600_000, proof_of_death_only=True)) is True
        t0 = time.time()
        assert pair(fx.stop("held")) == SILENT
        assert time.time() - t0 < 5
    finally:
        holder.kill()
        holder.wait()


def test_the_reminder_names_the_global_mcp_odd_review_review_status_tool_never_the_plugin_namespaced_one(fx):
    fx.on()
    reason = json.loads(fx.stop("s-name", env={"CLAUDE_PLUGIN_ROOT": "/opt/odd"}).stdout)["reason"]
    assert "mcp__odd-review__review_status" in reason
    assert "plugin_odd-claude" not in reason
    assert "this plugin's" not in reason


def test_the_reminder_names_the_odd_claude_command_without_claude_plugin_root(fx):
    fx.on()
    reason = json.loads(fx.stop("s-mod").stdout)["reason"]
    assert "odd-claude review-mode disable" in reason


def test_the_reminder_names_the_odd_claude_command_whatever_claude_plugin_root_is(fx):
    fx.on()
    reason = json.loads(fx.stop("s-root", env={"CLAUDE_PLUGIN_ROOT": "/opt/odd root"}).stdout)["reason"]
    assert "odd-claude review-mode disable" in reason and "/opt/odd root" not in reason
    assert "<plugin>" not in reason


def test_rdd_on_a_cwd_without_a_session_id_is_silent_and_logs_nothing(fx):
    fx.on()
    assert pair(hook("Stop", {"cwd": str(fx.repo), "stop_hook_active": False}, fx.data, env={"CLAUDE_PLUGIN_ROOT": None})) == SILENT
    assert "Stop settle" not in log_text(fx.data)
