"""The `retro` CLI (v9 has no cli/retro.spec.ts; its entry is covered by contract/retro.spec.ts and the lib spec): argument handling, notes and exit codes."""
import json

from odd_claude.cli.retro import retro_cli
from odd_claude.lib.state import StateOptions
from odd_claude.lib.transcript_path import record_transcript_path

from cli.clikit import base_env, run_py

SCHEMA = "odd-claude.retro/v1"
TX = [{"type": "user", "message": {"role": "user", "content": "hola"}}, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/x"}}]}}]


def transcript(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text("".join(json.dumps(x) + "\n" for x in TX))
    return str(p)


def test_invalid_transcript_path_is_a_note_not_an_error():
    r = retro_cli(["--transcript", "nope"], {})
    assert (r.exit_code, r.stdout) == (0, "Invalid transcript path (must be an absolute path ending in .jsonl); no retro to show.")
    j = json.loads(retro_cli(["--json", "--transcript", "nope"], {}).stdout)
    assert j == {"schema": SCHEMA, "note": "Invalid transcript path (must be an absolute path ending in .jsonl); no retro to show."}


def test_no_session_and_no_transcript_say_so():
    assert retro_cli([], {}).stdout == "No session id or transcript (pass --session <id> --data-dir <dir>, or --transcript <path>); no retro to show."


def test_a_session_without_a_recorded_path_and_an_unreadable_transcript(tmp_path):
    assert retro_cli(["--session", "s", "--data-dir", str(tmp_path)], {}).stdout == "No transcript path recorded for this session yet (it is saved at the next prompt)."
    assert retro_cli(["--transcript", str(tmp_path / "missing.jsonl")], {}).stdout == "Transcript unreadable."


def test_a_digest_in_text_and_json_from_a_transcript_and_from_a_recorded_session(tmp_path):
    path = transcript(tmp_path)
    text = retro_cli(["--transcript", path], {}).stdout
    assert text.startswith("odd-claude retro")
    j = json.loads(retro_cli(["--json", "--transcript", path], {}).stdout)
    assert j["schema"] == SCHEMA
    record_transcript_path({"session_id": "s", "transcript_path": path}, StateOptions(data_dir=str(tmp_path / "d")))
    assert retro_cli(["--session", "s", "--data-dir", str(tmp_path / "d")], {}).stdout == text


def test_the_entry_runs_as_a_script_and_exits_0_on_bad_input(tmp_path):
    r = run_py("retro", ["--transcript", "nope"], base_env(tmp_path))
    assert r.returncode == 0
    assert r.stdout.startswith("Invalid transcript path")
