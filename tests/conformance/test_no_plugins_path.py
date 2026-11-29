"""S2: no old plugin-dir payload path literal in src/, scripts/ or tests/ (the payload lives at `<repo>/payload`)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LITERAL = re.compile(r"""plugins(?:/|["'] */ *["']|["'] *, *["'])odd-claude""")
#: Exact files that may name the retired path: this test, the v9 e2e script (S6 removes it), and the base-commit capture of the TS contract case names (history data).
ALLOW = {"tests/conformance/test_no_plugins_path.py", "tests/contract/ts_case_names.txt", "scripts/tests/installer-e2e.sh"}  # the .sh is the v9 e2e script, T5 ports or deletes it
SKIP_DIRS = {"__pycache__", "bench", "fixtures"}  # tests/bench belongs to the bench port; fixtures hold recorded data


def test_no_plugins_odd_claude_literal_in_src_scripts_tests():
    hits = []
    for top in ("src", "scripts", "tests"):
        for p in sorted((ROOT / top).rglob("*")):
            rel = p.relative_to(ROOT).as_posix()
            if not p.is_file() or rel in ALLOW or SKIP_DIRS & set(p.relative_to(ROOT).parts) or p.suffix not in {".py", ".sh", ".md", ".txt", ".json"}:
                continue
            if LITERAL.search(p.read_text(encoding="utf-8", errors="replace")):
                hits.append(rel)
    assert hits == []
