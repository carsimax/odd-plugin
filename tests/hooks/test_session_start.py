"""Port of v9 hooks/session-start.spec.ts (5 `test(` calls; the two loops give 4 more cases): feature-document reinjection and pruning."""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from hooks.hookkit import hook

DOC = "# Reinject feature\nBranch: `feat/reinject`.\n\n## Specs\n- **S1** one\n\n## Tasks\n- T1 | S1 | worker | pending — open\n\n## Log\n- L1: only entry\n"


@pytest.fixture
def repo_with_doc(tmp_path):
    root = Path(os.path.realpath(tmp_path)) / "repo"
    root.mkdir()
    assert subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "feat/reinject"]).returncode == 0
    (root / "odd" / "tasks").mkdir(parents=True)
    (root / "odd" / "tasks" / "f.md").write_text(DOC, encoding="utf-8")
    return root, Path(os.path.realpath(tmp_path)) / "data"


def ctx(root, data, source) -> str:
    r = hook("SessionStart", {"session_id": "s-reinject-1", "cwd": str(root), "source": source}, data)
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize("source", ["compact", "resume"])
def test_compact_and_resume_append_the_active_feature_document_summary(repo_with_doc, source):
    root, data = repo_with_doc
    c = ctx(root, data, source)
    assert "Active ODD feature document (reinjected): odd/tasks/f.md" in c
    assert "Specs: S1" in c
    assert "T1 | S1 | worker | pending" in c
    assert "Coordinator mode: " in c
    for banned in ("Persona mode", "Cards directory:", "same language the user writes in"):
        assert banned not in c


@pytest.mark.parametrize("source", ["startup", "clear"])
def test_startup_and_clear_add_no_feature_document_summary(repo_with_doc, source):
    root, data = repo_with_doc
    assert "Active ODD feature document" not in ctx(root, data, source)


def test_compact_outside_a_git_repository_stays_silent_about_the_feature_document_and_does_not_fail(tmp_path):
    assert "Active ODD feature document" not in ctx(tmp_path, tmp_path / "d", "compact")


def test_prunes_per_session_files_older_than_7_days_keeping_fresh_current_and_locked_ones(tmp_path):
    old = time.time() - 8 * 86400
    for f in ["sessions/old.json", "sessions/cur.json", "sessions/held.json", "sessions/held.json.lock", "sessions/new.json", "status/old.json", "status/cur.json", "status/new.json"]:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("{}")
        if "new" not in f:
            os.utime(tmp_path / f, (old, old))
    hook("SessionStart", {"session_id": "cur", "source": "startup"}, tmp_path)
    assert not (tmp_path / "sessions/old.json").exists()
    assert not (tmp_path / "status/old.json").exists()
    for f in ["sessions/cur.json", "sessions/held.json", "sessions/held.json.lock", "sessions/new.json", "status/cur.json", "status/new.json"]:
        assert (tmp_path / f).exists(), f


def test_prune_keeps_the_current_ids_sanitized_files_and_leftovers_a_newer_schema_state_file_survives(tmp_path):
    old = time.time() - 8 * 86400
    kept = ["sessions/a_b.json", "status/a_b.json", "sessions/x.json.1.2.tmp", "sessions/y.json.lock.1.stale", "sessions/notes.txt"]
    for f in kept:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("{}")
        os.utime(tmp_path / f, (old, old))
    hook("SessionStart", {"session_id": "a/b", "source": "startup"}, tmp_path)
    for f in kept:
        assert (tmp_path / f).exists(), f
    v = tmp_path / "sessions" / "v.json"
    raw = json.dumps({"version": 2, "sessionId": "v", "data": {"keep": 1}}, separators=(",", ":"))
    v.write_text(raw)
    r = hook("PostToolUse", {"session_id": "v", "tool_name": "Read", "tool_response": "x"}, tmp_path)
    assert r.exit_code == 0
    assert v.read_text() == raw
    assert not Path(f"{v}.lock").exists()
