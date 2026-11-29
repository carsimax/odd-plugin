"""S4c: the session standing permission (keyed to the Git common dir, revoked by an epoch change, no pass limit)."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from odd_claude.review.mode import ModeOptions, set_review_mode
from odd_claude.review.session_permission import grant_session_permission, has_session_permission

from .test_mode import GIT_ENV, Fx


@pytest.fixture
def f(tmp_path):
    fx = Fx(tmp_path)
    Path(fx.repo, "a.txt").write_text("x\n")
    subprocess.run(["git", "-C", fx.repo, "add", "-A"], env=GIT_ENV, check=True)
    subprocess.run(["git", "-C", fx.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "i"], env=GIT_ENV, check=True)
    return fx


def worktree(f: Fx, name: str) -> str:
    path = str(f.dir / name)
    subprocess.run(["git", "-C", f.repo, "worktree", "add", "-q", "-b", name, path], env=GIT_ENV, check=True)
    return path


def test_a_grant_is_per_session_and_shared_by_the_worktrees_of_one_clone(f):
    wt = worktree(f, "wt")
    assert has_session_permission(f.repo, "s1", f.opts) is False
    grant_session_permission(f.repo, "s1", f.opts)
    assert has_session_permission(f.repo, "s1", f.opts) is True
    assert has_session_permission(wt, "s1", f.opts) is True, "worktrees share the Git common dir"
    assert has_session_permission(f.repo, "s2", f.opts) is False, "another session is not covered"


def test_a_global_mode_change_revokes_every_grant(f):
    set_review_mode("enable", "global", f.repo, f.opts)
    grant_session_permission(f.repo, "s1", f.opts)
    set_review_mode("disable", "global", f.repo, f.opts)
    set_review_mode("enable", "global", f.repo, f.opts)
    assert has_session_permission(f.repo, "s1", f.opts) is False


def test_a_clone_mode_change_revokes_the_clone_grants(f):
    grant_session_permission(f.repo, "s1", f.opts)
    set_review_mode("disable", "clone", f.repo, f.opts)
    set_review_mode("enable", "clone", f.repo, f.opts)
    assert has_session_permission(f.repo, "s1", f.opts) is False


def test_a_corrupt_or_foreign_permission_file_grants_nothing(f):
    grant_session_permission(f.repo, "s1", f.opts)
    p = Path(f.common, "odd-plugin", "session-permission.json")
    p.write_text("garbage")
    assert has_session_permission(f.repo, "s1", f.opts) is False
    p.write_text(json.dumps({"schema": "other", "sessions": {"s1": {"epoch": 0}}}))
    assert has_session_permission(f.repo, "s1", f.opts) is False


def test_two_worktrees_granting_concurrently_lose_no_grant(f):
    wt = worktree(f, "wt")
    sessions = [f"s{i}" for i in range(8)]
    errs: list[BaseException] = []

    def run(i: int, s: str) -> None:
        try:
            grant_session_permission(f.repo if i % 2 == 0 else wt, s, f.opts)
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=run, args=(i, s)) for i, s in enumerate(sessions)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errs == []
    assert all(has_session_permission(wt if i % 2 == 0 else f.repo, s, f.opts) for i, s in enumerate(sessions))
