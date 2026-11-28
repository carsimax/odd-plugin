"""Differential: SessionStart (context, scratch, sweep, prune, status, title, feature-document reinjection) against v9."""
import json
import os
import subprocess
import time

import pytest
from odd_claude.lib.background_subagents import write_background_subagents
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.profiles import use_profile
from odd_claude.lib.state import StateOptions

from hooks.hookkit import Duo, needs_v9, same_output

pytestmark = needs_v9

DOC = "# Reinject feature\nBranch: `feat/reinject`.\n\n## Specs\n- **S1** one\n\n## Tasks\n- T1 | S1 | worker | pending — open\n- T2 | S1 | worker | done — shipped\n\n## Log\n- L1: only entry\n- L2: T2 evidence\n"


def repo(sb):
    root = sb.work / "repo"
    root.mkdir()
    assert subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "feat/reinject"]).returncode == 0
    (root / "odd" / "tasks").mkdir(parents=True)
    (root / "odd" / "tasks" / "f.md").write_text(DOC, encoding="utf-8")


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact", None, 5])
def test_every_source_with_a_feature_document_matches_v9(tmp_path, source):
    d = Duo(tmp_path, repo)
    d.run("SessionStart", lambda i, sb: {"session_id": "s-reinject-1", "cwd": str(sb.work / "repo"), **({} if source is None else {"source": source})})
    d.same_tree(f"source {source}")


@pytest.mark.parametrize("inp", [{"cwd": "/w/p"}, {"session_id": ""}, {"session_id": "s", "cwd": ""}, {"session_id": "s", "cwd": 5}, {"session_id": "s", "cwd": "/w/p/\u0007bell‮"}, {"session_id": "a/b", "cwd": "/w/" + "x" * 90}, {"session_id": "s", "cwd": "/"}])
def test_cwd_and_session_shapes_match_v9(tmp_path, inp):
    d = Duo(tmp_path)
    d.run("SessionStart", json.dumps(inp, ensure_ascii=False))
    d.same_tree(json.dumps(inp))


def test_modes_profile_and_background_policy_lines_match_v9(tmp_path):
    d = Duo(tmp_path)

    def seed(sb):
        o = StateOptions(data_dir=str(sb.data))
        write_delegation_mode("organic", o)
        write_background_subagents("on", o)
        use_profile("economy", o)

    d.each(seed)
    d.run("SessionStart", {"session_id": "s1", "cwd": "/w/p", "source": "startup"})
    d.same_tree("modes")


def test_tombstone_sweep_and_prune_match_v9(tmp_path):
    d = Duo(tmp_path)
    old = time.time() - 8 * 86400

    def seed(sb):
        root = sb.data / "scratch"
        root.mkdir(parents=True)
        (root / ".rm-1-1000-old").mkdir()
        (root / f".rm-1-{int(time.time() * 1000) + 10**9}-new").mkdir()
        for f in ("sessions/old.json", "sessions/cur.json", "sessions/held.json", "sessions/held.json.lock", "sessions/new.json", "status/old.json", "status/cur.json", "sessions/x.json.1.2.tmp"):
            p = sb.data / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}")
            if "new" not in f:
                os.utime(p, (old, old))

    d.each(seed)
    d.run("SessionStart", {"session_id": "cur", "source": "startup"})
    assert sorted(p.name for p in (d.py.data / "sessions").iterdir()) == sorted(p.name for p in (d.v9.data / "sessions").iterdir())
    assert sorted(p.name for p in (d.py.data / "scratch").iterdir() if not p.name.startswith(".rm-1-")) == sorted(p.name for p in (d.v9.data / "scratch").iterdir() if not p.name.startswith(".rm-1-"))
    assert (d.py.data / "scratch" / ".rm-1-1000-old").exists() == (d.v9.data / "scratch" / ".rm-1-1000-old").exists() is False


def test_a_transcript_path_in_the_payload_is_recorded_like_v9(tmp_path):
    d = Duo(tmp_path)
    d.run("SessionStart", lambda i, sb: {"session_id": "s1", "transcript_path": str(sb.work / "t.jsonl"), "source": "resume"})
    d.run("SessionStart", {"session_id": "s2", "transcript_path": "relative/t.jsonl"})
    d.same_tree("transcript path")
