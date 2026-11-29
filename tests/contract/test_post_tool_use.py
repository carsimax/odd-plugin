"""Black-box tests of the PostToolUse hook through the hook runner entry."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .impl import PLUGIN_ROOT, entry, run


def tmp() -> str:
    return tempfile.mkdtemp(prefix="odd-post-")


def tmp_full() -> str:
    """A data dir with coordinator mode ON stored: the exploration notice is gated on it (organic is the default)."""
    d = tmp()
    assert run("coordinator", ["--action", "on", "--data-dir", d]).returncode == 0
    return d


def exploration(d: str, sid: str) -> dict:
    """Session state file `<dir>/sessions/<id>.json` is `{ version, data }`; returns `data.exploration`."""
    return json.loads(Path(d, "sessions", f"{sid}.json").read_text())["data"]["exploration"]


def test_cli_post_tool_use_exits_0_with_advisory_only_json_and_hooks_json_registers_it():
    """CLI: PostToolUse fixture exits 0 with advisory-only JSON; hooks.json registers it with a short timeout"""
    d = tmp_full()
    try:
        last = ""
        for _ in range(4):
            r = run("hook-runner", ["PostToolUse"], input=json.dumps({"session_id": "c1", "tool_name": "mcp__codegraph__codegraph_query", "tool_response": "x"}), env={**os.environ, "CLAUDE_PLUGIN_DATA": d})
            assert r.returncode == 0
            last = r.stdout
        assert re.search(r"Exploration budget", json.loads(last)["hookSpecificOutput"]["additionalContext"])
        cfg = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
        g = cfg["hooks"]["PostToolUse"][0]
        m = re.compile(f"^(?:{g['matcher']})$")
        for t in ["Read", "Grep", "Glob", "WebFetch", "WebSearch", "mcp__codegraph__x"]:
            assert m.search(t), t
        assert not m.search("Bash")
        assert not m.search("mcp__plugin_odd-claude_codegraph__x"), "the plugin-namespaced MCP name left the matcher with the plugin distribution"
        assert g["hooks"][0].get("timeout", 999) <= 10
        assert re.search(r'PostToolUse$', g["hooks"][0]["command"])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f2_fifo_transcript_path_is_ignored_without_hanging():
    """F2: a FIFO transcript_path is ignored without hanging"""
    d = tmp()
    try:
        fifo = os.path.join(d, "fifo")
        os.mkfifo(fifo)
        t0 = time.monotonic()
        r = run("hook-runner", ["PostToolUse"], input=json.dumps({"session_id": "f1", "tool_name": "Bash", "tool_response": "x", "transcript_path": fifo}), env={**os.environ, "CLAUDE_PLUGIN_DATA": d}, timeout=2)
        took = (time.monotonic() - t0) * 1000
        assert r.returncode == 0
        assert r.stdout == ""
        assert took < 1000, f"took {took} ms"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def run_one(d: str, sid: str) -> str:
    command, args = entry("hook-runner")
    p = subprocess.run([command, *args, "PostToolUse"], input=json.dumps({"session_id": sid, "tool_name": "Read", "tool_response": "x"}), capture_output=True, text=True, env={**os.environ, "CLAUDE_PLUGIN_DATA": d})
    assert p.returncode == 0, f"exit {p.returncode}"
    return p.stdout


def test_f1_ten_parallel_post_tool_use_count_exactly_and_notify_once():
    """F1: 10 parallel PostToolUse processes count exactly and notify exactly once"""
    d = tmp_full()
    try:
        with ThreadPoolExecutor(10) as ex:
            outs = list(ex.map(lambda _: run_one(d, "par"), range(10)))
        assert len([o for o in outs if "Exploration budget" in o]) == 1
        assert exploration(d, "par")["lookups"] == 10
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_f1_stress_ten_parallel_spawns_times_twenty_rounds():
    """F1 stress: 10 parallel spawns x 20 rounds always give 1 notice, lookups + logged lock timeouts == 10 and no leftover lock/marker files"""
    d = tmp_full()
    try:
        # The session-state lock waits ~1s and then fails open BY DESIGN (the hook logs "session state lock timeout"
        # and skips the increment). Under heavy CPU load a holder can be descheduled past that bound, so a round may
        # legitimately count fewer than 10. Every missing increment must be accounted for by one logged timeout.
        def timeouts() -> int:
            try:
                return len([line for line in Path(d, "logs", "hooks.log").read_text().split("\n") if "session state lock timeout" in line])
            except OSError:
                return 0

        logged = 0
        with ThreadPoolExecutor(10) as ex:
            for rnd in range(20):
                sid = f"stress{rnd}"
                outs = list(ex.map(lambda _: run_one(d, sid), range(10)))
                now = timeouts()
                lost = now - logged
                logged = now
                assert len([o for o in outs if "Exploration budget" in o]) == 1, f"round {rnd}"
                lookups = exploration(d, sid)["lookups"]
                assert lookups + lost == 10, f"round {rnd}: lookups {lookups} + logged lock timeouts {lost}"
        files = os.listdir(os.path.join(d, "sessions"))
        assert [f for f in files if not re.match(r"^stress\d+\.json$", f)] == []
    finally:
        shutil.rmtree(d, ignore_errors=True)
