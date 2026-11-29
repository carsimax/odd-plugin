"""S6/S8: the repository tracks no TS/JS or node manifests except the exact exempt paths."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LEGACY = re.compile(r"(\.(ts|tsx|js|mjs|cjs)$)|(^|/)package(-lock)?\.json$|(^|/)tsconfig[^/]*\.json$", re.IGNORECASE)
EXEMPT_FILES = {"payload/workflows/odd-4r-review.js"}  # Claude Code workflow format
EXEMPT_DIRS = ("bench/eval-tasks/", "bench/eval-tasks-hard/")  # eval task data repos


def _is_legacy(f):
    return bool(LEGACY.search(f)) and f not in EXEMPT_FILES and not f.startswith(EXEMPT_DIRS)


@pytest.mark.parametrize(
    "path",
    ["src/x.js", "a.cjs", "b.tsx", "c.d.ts", "t/y.mjs", "d/package.json", "package-lock.json",
     "tsconfig.base.json", "payload/workflows/other.js", "bench/eval-tasks-x/z.js", "Upper.JS"],
)
def test_matcher_flags(path):
    assert _is_legacy(path)


@pytest.mark.parametrize(
    "path",
    ["payload/workflows/odd-4r-review.js", "bench/eval-tasks/a.js", "bench/eval-tasks-hard/b.ts", "x.json"],
)
def test_matcher_allows(path):
    assert not _is_legacy(path)


def test_git_ls_files_has_no_legacy_js_outside_the_exemptions():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    hits = [f for f in files if _is_legacy(f)]
    assert hits == []


def test_exempt_paths_exist():
    assert (ROOT / "payload/workflows/odd-4r-review.js").is_file()
    assert (ROOT / "bench/eval-tasks").is_dir() and (ROOT / "bench/eval-tasks-hard").is_dir()
