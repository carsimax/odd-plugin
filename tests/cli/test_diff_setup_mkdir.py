"""Differential: the error text of a failing backups-dir `mkdir` in `setup --apply` (v9 `node dist/cli/setup.js` vs Python) keeps node's real errno
and the leaf path `<data>/backups`. Sandboxes live under tmp_path; chmod is undone in cleanup."""
import os

import pytest

from cli.clikit import needs_v9_cli
from cli.test_diff_setup import plain, run_both

pytestmark = [needs_v9_cli, pytest.mark.skipif(hasattr(os, "getuid") and os.getuid() == 0, reason="root ignores directory modes")]

APPLY = ["--mode", "plan", "--apply", "--settings", "{R}/settings.json"]


def build_readonly_data(r):
    plain(r)
    (r / "data").mkdir()
    os.chmod(r / "data", 0o500)


def build_readonly_parent(r):
    plain(r)
    (r / "ro").mkdir()
    os.chmod(r / "ro", 0o500)


def build_dangling_backups(r):
    plain(r)
    (r / "data").mkdir()
    os.symlink(r / "nowhere", r / "data" / "backups")


@pytest.mark.parametrize("name, build, data, code", [
    ("read-only data dir", build_readonly_data, "{R}/data", "EACCES"),
    ("read-only parent, data missing", build_readonly_parent, "{R}/ro/data", "EACCES"),
    ("dangling backups symlink", build_dangling_backups, "{R}/data", "ENOENT"),
])
def test_a_failing_backups_mkdir_reports_the_same_errno_and_path_as_v9(tmp_path, name, build, data, code):
    try:
        res = run_both(tmp_path, build, [[*APPLY, "--data-dir", data]])
    finally:
        for p in tmp_path.glob("*/ro"):
            os.chmod(p, 0o700)
        for p in tmp_path.glob("*/data"):
            os.chmod(p, 0o700)
    assert res[0] == 1 and f"{code}: " in res[2] and "mkdir '<R>/" in res[2] and res[2].endswith("backups'; settings left as they were\n")
