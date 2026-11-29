"""S6/S8: the repository tracks no TS/JS or node manifests except the exact exempt paths."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEGACY = re.compile(r"(\.(ts|tsx|js|mjs|cjs)$)|(^|/)package(-lock)?\.json$|(^|/)tsconfig[^/]*\.json$")
EXEMPT_FILES = {"payload/workflows/odd-4r-review.js"}  # Claude Code workflow format
EXEMPT_DIRS = ("bench/eval-tasks/", "bench/eval-tasks-hard/")  # eval task data repos


def test_git_ls_files_has_no_legacy_js_outside_the_exemptions():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    hits = [f for f in files if LEGACY.search(f) and f not in EXEMPT_FILES and not f.startswith(EXEMPT_DIRS)]
    assert hits == []


def test_exempt_paths_exist():
    assert (ROOT / "payload/workflows/odd-4r-review.js").is_file()
    assert (ROOT / "bench/eval-tasks").is_dir() and (ROOT / "bench/eval-tasks-hard").is_dir()
