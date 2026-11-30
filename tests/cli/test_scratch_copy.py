"""`odd-claude scratch-copy <dest>`: the verifier's workspace copy without `.git` and without guard-sensitive paths."""
import os

import pytest
from odd_claude.cli.scratch_copy import scratch_copy_cli
from odd_claude.lib.guards import guard_decision

SENSITIVE = [".env", ".env.local", "a/.netrc", "b/.ssh/id", "c/x.pem", "auth.json", "d/e/secrets/t", "f/.aws/credentials", "g/K.KEY"]
NORMAL = ["README.md", "src/app.py", "src/deep/er/mod.py", "c/ok.txt"]
# Pruned at the highest sensitive component, so a directory is listed instead of its children.
SKIPPED = {".env", ".env.local", "a/.netrc", "b/.ssh", "c/x.pem", "auth.json", "d/e/secrets", "f/.aws/credentials", "g/K.KEY", ".git", "sub/.git"}


@pytest.fixture
def tree(tmp_path):
    src = tmp_path / "src_tree"
    for rel in [*SENSITIVE, *NORMAL, ".git/config", "sub/.git/x"]:
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("data")
    (src / "src/app.py").chmod(0o755)
    return src, tmp_path / "out"


def run(src, out, monkeypatch):
    monkeypatch.chdir(src)
    return scratch_copy_cli([str(out / "work")])


def test_copies_normal_files_and_skips_git_and_every_sensitive_path(tree, monkeypatch):
    src, out = tree
    r = run(src, out, monkeypatch)
    assert r.exit_code == 0, r.stderr
    copied = {os.path.relpath(os.path.join(d, f), out / "work") for d, _, fs in os.walk(out / "work") for f in fs}
    assert copied == set(NORMAL)
    assert os.stat(out / "work/src/app.py").st_mode & 0o777 == 0o755
    assert set((out / "skipped.txt").read_text().splitlines()) == SKIPPED  # paths only, never contents
    assert str(out / "skipped.txt") in r.stdout


def test_nonempty_dest_is_rejected_and_left_untouched(tree, monkeypatch):
    src, out = tree
    (out / "work").mkdir(parents=True)
    (out / "work/keep").write_text("x")
    r = run(src, out, monkeypatch)
    assert r.exit_code != 0 and "not empty" in r.stderr
    assert [p.name for p in (out / "work").iterdir()] == ["keep"]


def test_dest_inside_source_is_rejected(tree, monkeypatch):
    src, _ = tree
    monkeypatch.chdir(src)
    r = scratch_copy_cli([str(src / "inside")])
    assert r.exit_code != 0 and "inside" in r.stderr
    assert not (src / "inside").exists()


def test_symlinks_are_copied_as_links_never_followed(tree, monkeypatch, tmp_path):
    src, out = tree
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_text("x")
    (src / "link").symlink_to(outside)
    assert run(src, out, monkeypatch).exit_code == 0
    assert os.path.islink(out / "work/link")


def test_missing_dest_argument_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    r = scratch_copy_cli([])
    assert r.exit_code == 2 and "usage" in r.stderr


def test_case_variants_and_nested_sensitive_names_are_skipped(tmp_path, monkeypatch):
    src = tmp_path / "s"
    for rel in [".ENV.local", "Secrets/x", "x/y/.aws/credentials", "A/.NETRC", "Auth.JSON", "id.PFX", ".SSH/id", "ok.txt"]:
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("d")
    (src / ".netrc").symlink_to(tmp_path / "nowhere")
    monkeypatch.chdir(src)
    assert scratch_copy_cli([str(tmp_path / "o/work")]).exit_code == 0
    assert sorted(os.listdir(tmp_path / "o/work")) == ["A", "ok.txt", "x"] and not os.listdir(tmp_path / "o/work/x/y/.aws")


def test_sockets_are_not_fatal_and_are_listed_as_skipped(tmp_path, monkeypatch):
    import shutil
    import socket
    import tempfile

    src = tempfile.mkdtemp(dir="/tmp")  # AF_UNIX paths are limited to ~104 bytes, so the source lives under a short path
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.bind(os.path.join(src, "d.sock"))
        open(os.path.join(src, "ok.txt"), "w").write("d")
        monkeypatch.chdir(src)
        r = scratch_copy_cli([str(tmp_path / "o/work")])
        assert r.exit_code == 0, r.stderr
        assert os.listdir(tmp_path / "o/work") == ["ok.txt"]
        assert (tmp_path / "o/skipped.txt").read_text().splitlines() == ["d.sock"]
    finally:
        sock.close()
        shutil.rmtree(src, ignore_errors=True)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_unreadable_directory_fails_non_zero(tree, monkeypatch):
    src, out = tree
    (src / "locked").mkdir()
    (src / "locked/f").write_text("d")
    (src / "locked").chmod(0)
    try:
        r = run(src, out, monkeypatch)
    finally:
        (src / "locked").chmod(0o755)
    assert r.exit_code == 1 and "locked" in r.stderr


def test_dest_that_is_a_file_and_relative_dest(tree, monkeypatch):
    src, out = tree
    out.mkdir()
    (out / "f").write_text("x")
    monkeypatch.chdir(src)
    r = scratch_copy_cli([str(out / "f")])
    assert r.exit_code == 1 and "is not a directory" in r.stderr
    r = scratch_copy_cli(["rel/work"])  # resolves against the source, so it is inside it
    assert r.exit_code == 1 and "inside" in r.stderr


def test_the_pretooluse_guard_allows_the_command():
    assert guard_decision({"tool_name": "Bash", "tool_input": {"command": 'odd-claude scratch-copy "$s/work"'}}) is None
