"""S4c: the session standing permission is in memory (upstream parity): keyed by the SHA-256 of the Git common dir, revoked explicitly,
epoch re-checked before a grant is stored, never revoked by an RDD mode change, no pass limit, nothing on disk."""
import subprocess
from pathlib import Path

import pytest

from odd_claude.review.mode import set_review_mode
from odd_claude.review.session_permission import SessionPermission, repository_identity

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


def test_a_grant_is_shared_by_the_worktrees_of_one_clone_and_not_by_another_clone(f, tmp_path):
    wt = worktree(f, "wt")
    p = SessionPermission()
    assert p.has(f.repo) is False
    assert p.grant(f.repo) is True
    assert p.has(f.repo) is True and p.has(wt) is True, "worktrees share the Git common dir"
    (tmp_path / "other").mkdir()
    other = Fx(tmp_path / "other")
    assert p.has(other.repo) is False
    assert repository_identity(f.repo) == repository_identity(wt) != repository_identity(other.repo)
    assert repository_identity(f.repo).startswith("sha256:") and len(repository_identity(f.repo)) == 71


def test_a_new_permission_object_is_another_session_and_holds_nothing(f):
    SessionPermission().grant(f.repo)
    assert SessionPermission().has(f.repo) is False


def test_revoke_removes_the_grant_advances_the_epoch_and_reports_whether_one_was_active(f):
    p = SessionPermission()
    p.grant(f.repo)
    assert p.epoch() == 0
    assert p.revoke(f.repo) is True
    assert p.epoch() == 1 and p.has(f.repo) is False
    assert p.revoke(f.repo) is False and p.epoch() == 2


def test_a_revoke_that_lands_between_reading_the_epoch_and_storing_the_grant_wins(f):
    p = SessionPermission()
    epoch = p.epoch()
    p.revoke(f.repo)
    assert p.grant(f.repo, epoch) is False
    assert p.has(f.repo) is False
    assert p.grant(f.repo, p.epoch()) is True


def test_an_rdd_mode_change_never_revokes_and_nothing_is_written_to_disk(f):
    p = SessionPermission()
    p.grant(f.repo)
    for scope in ("global", "clone"):
        set_review_mode("disable", scope, f.repo, f.opts)
        set_review_mode("enable", scope, f.repo, f.opts)
    assert p.has(f.repo) is True
    assert not Path(f.common, "odd-plugin", "session-permission.json").exists()
    assert "epoch" not in Path(f.data, "review-mode.json").read_text()


def test_deleting_the_mode_files_never_revives_a_revoked_permission(f):
    p = SessionPermission()
    set_review_mode("enable", "global", f.repo, f.opts)
    p.grant(f.repo)
    p.revoke(f.repo)
    set_review_mode("disable", "global", f.repo, f.opts)
    Path(f.data, "review-mode.json").unlink()
    assert p.has(f.repo) is False


def test_outside_a_git_repository_nothing_is_granted(tmp_path):
    p = SessionPermission()
    assert p.has(str(tmp_path)) is False
    with pytest.raises(Exception):
        p.grant(str(tmp_path))
