"""Differential: `python -m odd_claude.cli.retro` against `node dist/cli/retro.js` (exit code, stdout, stderr) on the same transcripts and argv."""
import json
import os
from pathlib import Path

import pytest
from odd_claude.lib.state import StateOptions
from odd_claude.lib.transcript_path import record_transcript_path

from cli.clikit import assert_same, base_env, needs_v9_cli

pytestmark = needs_v9_cli


def use(name, id_, **inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": id_, "name": name, "input": inp}]}}


TX = [
    {"type": "user", "message": {"role": "user", "content": "hola, qué tal"}},
    use("Read", "t1", file_path="/a/b.ts"),
    use("Read", "t2", file_path="/a/b.ts"),
    use("Edit", "t3", file_path="/a/b.ts"),
    use("Edit", "t4", file_path="/a/b.ts"),
    use("Bash", "t5", command="npm test"),
    use("Bash", "t6", command="npm test"),
    {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t5", "is_error": True, "content": "boom"}]}},
    use("Write", "t7", file_path="/r/odd/tasks/f.md"),
    {"type": "user", "message": {"role": "user", "content": "otro mensaje"}},
]


@pytest.fixture
def world(tmp_path):
    base = Path(os.path.realpath(tmp_path))
    data = base / "data"
    good = base / "good.jsonl"
    good.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in TX), encoding="utf-8")
    empty = base / "empty.jsonl"
    empty.write_text("")
    record_transcript_path({"session_id": "good", "transcript_path": str(good)}, StateOptions(data_dir=str(data)))
    return base, data, good, empty


def cases(world):
    base, data, good, empty = world
    d = ["--data-dir", str(data)]
    return [
        [],
        ["--json"],
        ["--transcript", "nope"],
        ["--json", "--transcript", "nope"],
        ["--transcript", "/abs/but/not-jsonl.txt"],
        ["--transcript", str(good)],
        ["--json", "--transcript", str(good)],
        ["--transcript", str(empty)],
        ["--json", "--transcript", str(empty)],
        ["--transcript", str(base / "missing.jsonl")],
        ["--session", "good", *d],
        ["--json", "--session", "good", *d],
        ["--session", "unknown", *d],
        ["--json", "--session", "unknown", *d],
    ]


def test_retro_cli_matches_v9_for_every_argument_shape(world):
    base = world[0]
    for argv in cases(world):
        assert_same("retro", argv, base_env(base), mask=str(base))
