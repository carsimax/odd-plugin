"""Differential: `python -m odd_claude.cli.stats` against `node dist/cli/stats.js` on the same argv and sandboxed data dir (exit code, stdout, stderr)."""
import json
import os
from pathlib import Path

import pytest
from odd_claude.lib.state import StateOptions, update_session_state
from odd_claude.lib.transcript_path import record_transcript_path

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli

ASSISTANT = {"type": "assistant", "timestamp": "2026-01-01T00:00:00.000Z", "message": {"id": "m1", "model": "claude-x", "usage": {"input_tokens": 1200, "output_tokens": 340, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 100}}}
ASSISTANT2 = {**ASSISTANT, "timestamp": "2026-01-01T00:05:30.000Z", "message": {**ASSISTANT["message"], "id": "m2", "model": "claude-y"}}


@pytest.fixture
def world(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    data = base / "data"
    data.mkdir()
    good = base / "good.jsonl"
    good.write_text("".join(json.dumps(x) + "\n" for x in (ASSISTANT, ASSISTANT2, {"type": "user"})))
    opts = StateOptions(data_dir=str(data))
    record_transcript_path({"session_id": "good", "transcript_path": str(good)}, opts)
    record_transcript_path({"session_id": "bad", "transcript_path": str(base / "missing.jsonl")}, opts)
    update_session_state("good", lambda s: {**s, "subagents": [{"id": "a1", "type": "odd-worker", "startedAt": 1000, "endedAt": 66000}, {"id": "a2", "type": "odd-explore", "startedAt": 2000}], "exploration": {"lookups": 3, "bytes": 1234, "notified": False}}, opts)
    return base, data


ARGVS = [
    [],
    ["--session", ""],
    ["--json"],
    ["--session", "good"],
    ["--json", "--session", "good"],
    ["--session", "bad"],
    ["--json", "--session", "bad"],
    ["--session", "unknown"],
    ["--json", "--session", "unknown"],
]


@pytest.mark.parametrize("argv", ARGVS, ids=[" ".join(a) or "no-args" for a in ARGVS])
def test_stats_cli_matches_v9(world, argv):
    base, data = world
    assert_same("stats", [*argv, "--data-dir", str(data)], base_env(base), mask=str(base))


def test_data_dir_through_the_environment_matches_v9(world):
    base, data = world
    assert_same("stats", ["--session", "good"], {**base_env(base), "ODD_CLAUDE_DATA": str(data)}, mask=str(base))
