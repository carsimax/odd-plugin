"""S3 ("Stop blocks only where v9 blocks"): differential Stop cases, at least one per `test(` of hooks/stop.spec.ts (13) and
contract/stop.spec.ts (2). Each case builds the same repository and data state for v9 (`node plugins/odd-claude/dist/hooks/run.js Stop`)
and for Python (`python -m odd_claude.hooks.run Stop`), then sends the same Stop inputs to both and asserts identical stdout and exit code.
Review state (declines, started and acknowledged reviews, the RDD mode) is written by the Phase 3 Python engine on both sides."""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from lib.conftest import norm_prog
from odd_claude.lib.lock import LockOptions, acquire_lock
from odd_claude.lib.state import StateOptions, session_state_path
from odd_claude.review.ack import acknowledge_approved
from odd_claude.review.consent import record_decline
from odd_claude.review.start import start_review
from odd_claude.review.status import review_status

from hooks.hookkit import Duo, git, needs_v9, run_py, run_v9, spawn_env, tree
from hooks.stopkit import PKG_DEP, Fx

pytestmark = needs_v9


def duo(tmp_path, dirty="high", on=True, origin=False) -> Duo:
    def build(sb):
        f = Fx(sb.work, dirty, data=sb.data)
        if origin:
            f.with_origin()
        if on:
            f.on()
        return f

    return Duo(tmp_path, build)


def stop(d: Duo, session="s1", **extra):
    return d.run("Stop", lambda i, sb: {"session_id": session, "cwd": str(d.built[i].repo), "stop_hook_active": False, **extra})


SILENT = (0, "")


def test_rdd_off_default_and_disabled(tmp_path):
    d = duo(tmp_path, on=False)
    assert stop(d) == SILENT
    d.each(lambda sb: d.built[0 if sb is d.v9 else 1].mode("disable"))
    assert stop(d) == SILENT


def test_rdd_on_high_risk_block_once_per_session_and_candidate(tmp_path):
    d = duo(tmp_path)
    code, out = stop(d)
    assert code == 0 and json.loads(out)["decision"] == "block"
    assert stop(d) == SILENT
    assert json.loads(stop(d, "s2")[1])["decision"] == "block"
    for f in d.built:
        (f.repo / "package.json").write_text('{"name":"x","dependencies":{"left-pad":"2.0.0"}}\n')
    assert json.loads(stop(d)[1])["decision"] == "block"
    assert stop(d) == SILENT
    d.same_tree("the reminded-candidates state written by Stop")


def test_the_hook_only_reads_no_review_authority(tmp_path):
    d = duo(tmp_path)
    assert json.loads(stop(d)[1])["decision"] == "block"
    listing = [sorted(os.listdir(f"{f.common_dir}/odd-plugin")) if os.path.exists(f"{f.common_dir}/odd-plugin") else [] for f in d.built]
    assert listing[0] == listing[1]


def test_silent_when_not_due_absent_or_stop_hook_active(tmp_path):
    low, none, active = duo(tmp_path / "low", "low"), duo(tmp_path / "none", "none"), duo(tmp_path / "active")
    assert stop(low) == SILENT
    assert stop(none) == SILENT
    assert stop(active, stop_hook_active=True) == SILENT
    assert active.run("Stop", lambda i, sb: {"session_id": "s1", "cwd": str(active.built[i].dir / "elsewhere")}) == SILENT
    assert active.run("Stop", {"session_id": "s1"}) == SILENT
    assert active.run("Stop", lambda i, sb: {"cwd": str(active.built[i].repo)}) == SILENT


def test_clone_disabled_overrides_the_global_switch(tmp_path):
    d = duo(tmp_path)
    for f in d.built:
        f.mode("disable", "clone")
    assert stop(d) == SILENT
    for f in d.built:
        f.mode("enable", "clone")
    assert json.loads(stop(d)[1])["decision"] == "block"


def test_declined_candidate(tmp_path):
    d = duo(tmp_path)
    for f in d.built:
        identity = review_status(str(f.repo))["target_identity"]
        record_decline(f.common_dir, {"target_identity": identity, "projection": "workspace", "risk_level": "high", "declined_at": "2026-01-01T00:00:00.000Z"})
    assert stop(d) == SILENT


def test_consumed_or_under_review_candidate(tmp_path):
    consumed, live = duo(tmp_path / "c"), duo(tmp_path / "l")
    low = lambda s, r: {"level": "low", "reasons": [{"code": "non_executable_only"}], "evidence": []}  # noqa: E731
    high = lambda s, r: {"level": "high", "reasons": [{"code": "shell_source", "signal": "shell_process", "path": "package.json"}], "evidence": ["x"]}  # noqa: E731
    for f in consumed.built:
        o = start_review({"cwd": str(f.repo), "target": {"kind": "current-changes"}, "consent": "granted", "riskAssessor": low})
        a = o["result"]["acknowledgement"]
        acknowledge_approved(f.common_dir, {"lineage": a["lineage_id"], "target": a["target_identity"], "expectedRevision": a["expected_revision"], "token": a["token"]})
    assert stop(consumed) == SILENT
    for f in live.built:
        assert start_review({"cwd": str(f.repo), "target": {"kind": "current-changes"}, "consent": "granted", "riskAssessor": high})["status"] == "started"
    assert stop(live) == SILENT


def test_committed_candidate_blocks_once_and_a_low_risk_commit_is_not_due(tmp_path):
    d = duo(tmp_path, "none", origin=True)
    assert stop(d) == SILENT
    for f in d.built:
        (f.repo / "package.json").write_text(PKG_DEP)
        git(f.repo, "commit", "-q", "-am", "deps")
    # the two sides hold commits with different hashes: compare the shape, not the base ref
    outs = []
    for sb, runner in d.sides:
        i = 0 if sb is d.v9 else 1
        r = runner("Stop", json.dumps({"session_id": "s1", "cwd": str(d.built[i].repo), "stop_hook_active": False}), spawn_env(sb.data, sb.home), cwd=sb.work)
        outs.append(json.loads(r.stdout))
    assert outs[0]["decision"] == outs[1]["decision"] == "block"
    import re

    mask = lambda o: re.sub(r"[0-9a-f]{40}", "<sha>", sb_norm(o["reason"]))  # noqa: E731
    sb_norm = lambda t: norm_prog(t.replace(str(d.v9.base), "<S>").replace(str(d.py.base), "<S>"))  # noqa: E731
    assert mask(outs[0]) == mask(outs[1])
    assert stop(d) == SILENT
    for f in d.built:
        git(f.repo, "reset", "-q", "--hard", "HEAD~1")
        (f.repo / "README.md").write_text("# t\n\ndocs\n")
        git(f.repo, "commit", "-q", "-am", "docs")
    assert stop(d, "s9") == SILENT


def test_stop_keeps_recording_the_idle_status(tmp_path):
    d = duo(tmp_path)
    stop(d, "sess-idle")
    stop(d, "sess-idle2")
    d.same_tree("status files")
    assert json.loads(Path(d.py.data, "status", "sess-idle.json").read_text())["state"] == "idle"


def test_session_lock_held_by_a_live_pid_is_silent_and_fast(tmp_path):
    d = duo(tmp_path)
    holders = []
    try:
        for sb in (d.v9, d.py):
            h = subprocess.Popen(["sleep", "30"])
            holders.append(h)
            lock = f"{session_state_path('held', StateOptions(data_dir=str(sb.data)))}.lock"
            os.makedirs(sb.data / "sessions", exist_ok=True)
            assert acquire_lock(lock, h.pid, LockOptions(stale_ms=600_000, proof_of_death_only=True)) is True
        t0 = time.time()
        assert stop(d, "held") == SILENT
        assert time.time() - t0 < 10
    finally:
        for h in holders:
            h.kill()
            h.wait()


def test_the_reminder_names_the_global_review_status_tool(tmp_path):
    d = duo(tmp_path)
    code, out = d.run("Stop", lambda i, sb: {"session_id": "s-name", "cwd": str(d.built[i].repo), "stop_hook_active": False}, env={"CLAUDE_PLUGIN_ROOT": "/opt/odd"})
    assert "mcp__odd-review__review_status" in json.loads(out)["reason"]


def test_the_root_resolves_from_the_module_location_without_claude_plugin_root(tmp_path):
    d = duo(tmp_path)
    code, out = stop(d, "s-mod")
    assert "odd-claude review-mode disable" in json.loads(out)["reason"]


def test_the_reminder_names_claude_plugin_root_with_a_space(tmp_path):
    d = duo(tmp_path)
    code, out = d.run("Stop", lambda i, sb: {"session_id": "s-root", "cwd": str(d.built[i].repo), "stop_hook_active": False}, env={"CLAUDE_PLUGIN_ROOT": "/opt/odd root"})
    assert "odd-claude review-mode disable" in json.loads(out)["reason"]


# ---- contract/stop.spec.ts ----


def _race(runner, sb, f, n=10):
    outs = []

    def one(i):
        env = spawn_env(sb.data, sb.home)
        r = runner("Stop", json.dumps({"session_id": "race", "cwd": str(f.repo), "stop_hook_active": False}), env, cwd=sb.work)
        outs.append((r.returncode, r.stdout))

    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return outs


def test_contract_10_concurrent_stop_processes_exactly_one_block_every_exit_0(tmp_path):
    d = duo(tmp_path)
    summary = []
    for (sb, runner), f in zip(d.sides, d.built):
        outs = _race(runner, sb, f)
        assert [c for c, _ in outs] == [0] * 10
        blocks = [o for _, o in outs if o.strip() != ""]
        assert len(blocks) == 1
        assert json.loads(blocks[0])["decision"] == "block"
        summary.append((len(outs), len(blocks)))
    assert summary[0] == summary[1]


def test_contract_t6_fast_path_zero_git_processes_with_the_switch_unset_or_off(tmp_path):
    d = duo(tmp_path, on=False)
    counts = {}
    for (sb, runner), f in zip(d.sides, d.built):
        bin_dir = sb.base / "rec-bin"
        bin_dir.mkdir()
        log = sb.base / "git-calls.log"
        log.write_text("")
        real = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True).stdout.strip()
        shim = bin_dir / "git"
        shim.write_text(f"#!/bin/sh\necho \"$*\" >> '{log}'\nexec {real} \"$@\"\n")
        shim.chmod(0o755)
        env = spawn_env(sb.data, sb.home, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})

        def go(session, runner=runner, env=env, f=f, sb=sb):
            r = runner("Stop", json.dumps({"session_id": session, "cwd": str(f.repo), "stop_hook_active": False}), env, cwd=sb.work)
            return r.returncode, r.stdout

        def count(log=log):
            return len([x for x in log.read_text().split("\n") if x])

        assert go("fast-unset") == (0, "")
        assert count() == 0, log.read_text()
        f.mode("disable")  # reads the mode back through git: not under test
        log.write_text("")
        assert go("fast-off") == (0, "")
        assert count() == 0, log.read_text()
        f.on()
        out = go("fast-on")
        assert json.loads(out[1])["decision"] == "block"
        assert count() > 0
        counts[sb.base.name] = True
    assert set(counts) == {"v9", "py"}
