"""Retired card and persona text must not ship (port of the TS rules-from-cards and always-on-context text checks). Checks take a payload root so mutation tests can run them on a tmp_path copy."""
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "payload"
DIRS = ("claude-md", "skills", "agents", "rules", "support")
FILES = ("output-styles/odd.md", "README.md")
MANUAL = ROOT.parent / "docs" / "manual.md"  # the former plugin README; mutation copies stage it as <root>/README.md
CARD_RE = re.compile(r"cards/|[Rr]ead a card")
TRACKING_CARD_RE = re.compile(r"cards/(tracking|memory)\.md|<cards>/(tracking|memory)\.md")
PERSONA_RE = re.compile(r"odd-persona|writePersona")


def shipped_md(root: Path, dirs=DIRS) -> list[Path]:
    return [p for d in dirs if (root / d).is_dir() for p in sorted((root / d).rglob("*.md"))] + [root / f for f in FILES if (root / f).exists()] + ([MANUAL] if root == ROOT else [])


def hits(root: Path, pattern: re.Pattern, dirs=DIRS) -> list[str]:
    return [str(p.relative_to(root.parent) if p == MANUAL else p.relative_to(root)) for p in shipped_md(root, dirs) if pattern.search(p.read_text(encoding="utf-8"))]


def persona_problems(root: Path) -> list[str]:
    bad = hits(root, PERSONA_RE, ("claude-md", "skills", "agents", "rules"))
    if (root / "skills" / "odd-persona").exists():
        bad.append("skills/odd-persona")
    return bad


def card_problems(root: Path) -> list[str]:
    bad = hits(root, CARD_RE) + hits(root, TRACKING_CARD_RE, ("claude-md", "skills", "agents", "rules"))
    if (root / "cards").exists():
        bad.append("cards")
    return bad


def _copy(tmp_path: Path) -> Path:
    for d in (*DIRS, "output-styles"):
        shutil.copytree(ROOT / d, tmp_path / d)
    shutil.copy(MANUAL, tmp_path / "README.md")
    return tmp_path


def test_no_retired_card_text():
    assert card_problems(ROOT) == []


def test_no_retired_persona_text():
    assert persona_problems(ROOT) == []


def test_mutation_retired_cards_text(tmp_path):
    root = _copy(tmp_path)
    with (root / "rules" / "odd-skills.md").open("a", encoding="utf-8") as f:
        f.write("\nRead a card under cards/tracking.md\n")
    assert "rules/odd-skills.md" in card_problems(root)


def test_mutation_retired_persona_text(tmp_path):
    root = _copy(tmp_path)
    with (root / "rules" / "odd-skills.md").open("a", encoding="utf-8") as f:
        f.write("\nRun /odd-persona to switch.\n")
    assert "rules/odd-skills.md" in persona_problems(root)
