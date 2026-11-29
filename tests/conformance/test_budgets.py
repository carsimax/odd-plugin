"""Payload byte budgets (port of the TS rules-from-cards and always-on-context budget checks). Each check takes a payload root so a mutation test can run it on a tmp_path copy."""
import re
import shutil
from pathlib import Path

from odd_claude.installer.claude_md import read_desired_blocks
from odd_claude.installer.placeholders import resolve_placeholders

ROOT = Path(__file__).resolve().parents[2] / "plugins" / "odd-claude"
RULES_BUDGET = 24_000
CLAUDE_MD_BUDGET = 80_000
STYLE_BUDGET = 8_000
# A long resolved root so placeholder expansion cannot hide a budget overrun.
VALUES = {"root": "/Users/someone/.odd-claude/current", "data": "/Users/someone/.odd-claude/data"}


def _size(s: str) -> int:
    return len(s.encode("utf-8"))


def always_on_rules_bytes(root: Path) -> int:
    total = 0
    for f in (root / "rules").glob("*.md"):
        text = f.read_text(encoding="utf-8")
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not (fm and re.search(r"^paths:", fm.group(1), re.M)):
            total += _size(text)
    return total


def rendered_claude_md_bytes(root: Path) -> int:
    blocks = read_desired_blocks(str(root), lambda s: resolve_placeholders(s, VALUES))
    return sum(_size(f"<!-- odd-claude:{b['id']} -->\n{b['text']}\n<!-- /odd-claude:{b['id']} -->\n") for b in blocks) + max(len(blocks) - 1, 0)


def output_style_bytes(root: Path) -> int:
    return _size((root / "output-styles" / "odd.md").read_text(encoding="utf-8"))


def _copy(tmp_path: Path, *dirs: str) -> Path:
    for d in dirs:
        shutil.copytree(ROOT / d, tmp_path / d)
    return tmp_path


def test_always_on_rules_within_budget():
    total = always_on_rules_bytes(ROOT)
    assert 0 < total <= RULES_BUDGET


def test_rendered_claude_md_within_budget():
    total = rendered_claude_md_bytes(ROOT)
    assert 0 < total <= CLAUDE_MD_BUDGET


def test_output_style_within_budget():
    assert 0 < output_style_bytes(ROOT) < STYLE_BUDGET


def test_mutation_oversized_always_on_rules(tmp_path):
    root = _copy(tmp_path, "rules")
    with (root / "rules" / "odd-skills.md").open("a", encoding="utf-8") as f:
        f.write("x" * RULES_BUDGET)
    assert always_on_rules_bytes(root) > RULES_BUDGET


def test_mutation_oversized_claude_md(tmp_path):
    root = _copy(tmp_path, "claude-md")
    first = sorted((root / "claude-md").glob("*.md"))[0]
    with first.open("a", encoding="utf-8") as f:
        f.write("x" * CLAUDE_MD_BUDGET)
    assert rendered_claude_md_bytes(root) > CLAUDE_MD_BUDGET


def test_mutation_oversized_output_style(tmp_path):
    root = _copy(tmp_path, "output-styles")
    with (root / "output-styles" / "odd.md").open("a", encoding="utf-8") as f:
        f.write("x" * STYLE_BUDGET)
    assert not output_style_bytes(root) < STYLE_BUDGET
