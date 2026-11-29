"""Conformance of docs/contracts/test-mapping.md: every TS contract test name at base commit 570a47a (the 88 listed in
ts_case_names.txt) appears in the mapping table with a pytest test that exists or `dropped: <reason>`."""
import re
from pathlib import Path

from .impl import REPO_ROOT

NAMES = [n for n in (Path(__file__).parent / "ts_case_names.txt").read_text().split("\n") if n]
DOC = REPO_ROOT / "docs" / "contracts" / "test-mapping.md"


def table() -> dict[str, str]:
    rows: dict[str, str] = {}
    for line in DOC.read_text().split("\n"):
        if line.startswith("| ") and line.endswith(" |") and not line.startswith("| TS test name"):
            name, _, target = line[2:-2].partition(" | ")
            rows[name] = target
    return rows


def test_fixture_lists_the_88_ts_cases():
    assert len(NAMES) == 88 and len(set(NAMES)) == 88


def test_every_ts_case_is_mapped_to_an_existing_pytest_test_or_dropped_with_a_reason():
    rows = table()
    missing = [n for n in NAMES if n not in rows]
    assert missing == [], f"not in {DOC.name}: {missing}"
    assert sorted(rows) == sorted(NAMES), "the table has no row outside the fixture"
    dropped = 0
    for name in NAMES:
        target = rows[name]
        if target.startswith("dropped: "):
            assert len(target) > len("dropped: ") + 20, f"{name}: a dropped case states its reason"
            dropped += 1
            continue
        path, _, fn = target.partition("::")
        file = REPO_ROOT / path
        assert file.is_file(), f"{name}: {path} does not exist"
        assert re.search(rf"^def {re.escape(fn)}\(", file.read_text(), re.M), f"{name}: {path} has no test {fn}"
    assert dropped == 11
