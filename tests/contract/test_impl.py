"""The positive control and the isolation rule of the contract suite."""
import ast
import re
from pathlib import Path

import pytest

from .impl import ENTRY_NAMES, IMPL, entry

HERE = Path(__file__).parent
# the only modules outside this package a contract test may import: the standard library and the payload-root resolver (F8)
ALLOWED_OUTSIDE = {"odd_claude.lib.root"}


def test_odd_impl_py():
    """ODD_IMPL=py"""
    assert IMPL == "py"


def test_resolver_resolves_ported_entries_and_names_missing():
    """the resolver resolves the ported entries and names the missing one otherwise (py), and resolves every entry for ts"""
    for n in ENTRY_NAMES:
        command, args = entry(n)
        assert len(args) > 0, n
    with pytest.raises(RuntimeError, match=re.escape('ODD_IMPL=py: no Python entry for "nope"')):
        entry("nope")


def test_ported_entry_is_interpreter_running_its_module():
    """py: a ported entry is the repo venv interpreter running its module, and the kill preload stays a review-server option"""
    assert entry("review-mode")[1] == ["-m", "odd_claude.cli.review_mode"]
    assert re.search(r"src/odd_claude/mcp/__main__\.py$", entry("review-server")[1][0])
    assert Path(entry("review-server")[1][0]).exists()
    assert entry("review-mode")[0] == __import__("sys").executable
    with pytest.raises(RuntimeError, match='kill preload only applies to "review-server"'):
        entry("review-mode", preload=True)
    assert entry("review-server", preload=True)[1][0] == "-P"


def test_no_contract_file_imports_outside_contract():
    """no file under src/contract imports a path outside src/contract other than node:*"""
    files = sorted(HERE.glob("*.py"))
    assert len(files) > 5, f"contract files found: {files}"
    offenders: list[str] = []
    stdlib = __import__("sys").stdlib_module_names
    for f in files:
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue  # relative: inside this package
                mods = [node.module or ""]
            else:
                continue
            for m in mods:
                if m.split(".")[0] in stdlib or m in ALLOWED_OUTSIDE or m == "pytest":
                    continue
                offenders.append(f"{f.name} imports {m}")
    assert offenders == []
