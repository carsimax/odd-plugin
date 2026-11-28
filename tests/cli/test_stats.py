"""Port of v9 cli/stats.spec.ts (1 `test(` call) plus the CLI's own contract: text and JSON output, exit codes, the entry as a script."""
import json
import subprocess
import sys

from odd_claude.cli.stats import stats_cli
from odd_claude.lib.state import StateOptions
from odd_claude.lib.transcript_path import record_transcript_path

from cli.clikit import base_env, run_py


def test_s27_note_says_transcript_unreadable_only_when_the_read_failed(tmp_path):
    env = {"ODD_CLAUDE_DATA": str(tmp_path)}
    ok = tmp_path / "ok.jsonl"
    ok.write_text(json.dumps({"type": "assistant", "message": {"id": "m", "model": "x", "usage": {"input_tokens": 1, "output_tokens": 1}}}) + "\n")
    record_transcript_path({"session_id": "good", "transcript_path": str(ok)}, StateOptions(env=env))
    record_transcript_path({"session_id": "bad", "transcript_path": str(tmp_path / "missing.jsonl")}, StateOptions(env=env))
    good = json.loads(stats_cli(["--json", "--session", "good"], env).stdout)
    assert good.get("transcript") is not None
    assert "note" not in good
    assert json.loads(stats_cli(["--json", "--session", "bad"], env).stdout)["note"] == "Transcript unreadable."


def test_no_session_id_prints_the_hint_and_exits_0():
    r = stats_cli([], {})
    assert (r.exit_code, r.stdout) == (0, "No session id (pass --session <id>); no stats to show.")
    assert stats_cli(["--session", ""], {}).stdout == "No session id (pass --session <id>); no stats to show."


def test_a_session_without_a_recorded_transcript_says_so_in_text_and_json(tmp_path):
    env = {"ODD_CLAUDE_DATA": str(tmp_path)}
    text = stats_cli(["--session", "nope"], env)
    assert text.exit_code == 0
    assert "No transcript path recorded for this session yet (it is saved at the next prompt)." in text.stdout
    j = json.loads(stats_cli(["--json", "--session", "nope"], env).stdout)
    assert j["schema"] == "odd-claude.stats/v1" and j["session"] == "nope" and j["subagents"] == []


def test_data_dir_flag_pins_the_data_dir(tmp_path):
    d = tmp_path / "pinned"
    d.mkdir()
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "assistant", "message": {"id": "m", "model": "x", "usage": {"input_tokens": 1, "output_tokens": 1}}}) + "\n")
    record_transcript_path({"session_id": "s", "transcript_path": str(t)}, StateOptions(data_dir=str(d)))
    out = stats_cli(["--session", "s", "--data-dir", str(d)], {"ODD_CLAUDE_DATA": str(tmp_path / "other")}).stdout
    assert out.startswith("odd-claude stats (this session, local data only)\nturns")


def test_the_entry_runs_as_a_script_and_always_exits_0(tmp_path):
    r = run_py("stats", ["--session", "s", "--data-dir", str(tmp_path)], base_env(tmp_path))
    assert r.returncode == 0
    assert r.stdout.endswith("\n") and "odd-claude stats" in r.stdout
