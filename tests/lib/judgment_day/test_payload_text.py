"""S5c/S5d: the JD skill, references and agent bodies carry the upstream wording; the judges have no Bash (upstream Claude agents)."""
import re
from pathlib import Path

PAYLOAD = Path(__file__).resolve().parents[3] / "payload"
JD_FILES = ["skills/judgment-day/SKILL.md", "skills/judgment-day/references/prompts-and-formats.md", "agents/odd-jd-fix.md"]


def read(rel: str) -> str:
    return (PAYLOAD / rel).read_text(encoding="utf-8")


def frontmatter(rel: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", read(rel), re.S)
    return dict(re.findall(r"^([\w-]+):\s*(.+)$", m.group(1), re.M))


def test_the_hash_preimage_paragraph_is_upstream_and_the_odd_only_recipe_is_gone():
    for rel in JD_FILES:
        text = read(rel)
        if rel.endswith("odd-jd-fix.md"):  # the agent states the short form; the skill and its reference hold the paragraph
            continue
        for phrase in ("JSON array of the dispatched rows", "compact, sorted-keys", "covers the dispatched rows only", "A rejected dispatch states the expected digest." if rel.endswith("SKILL.md") else "Frozen ledger SHA-256"):
            assert phrase in text, (rel, phrase)
    for path in (PAYLOAD / "skills" / "judgment-day").rglob("*"):
        if path.is_file():
            assert "jq -S" not in path.read_text(encoding="utf-8") and "shasum" not in path.read_text(encoding="utf-8"), path
    assert "No hook enforces this dispatch shape" not in read("skills/judgment-day/SKILL.md")


def test_the_odd_only_fix_agent_rules_are_dropped_and_the_rollback_unit_rule_is_kept():
    text = read("agents/odd-jd-fix.md")
    assert "stop and report what is missing" not in text and "Never stage, commit, push, or delegate" not in text
    assert "independent rollback boundary" in text


def test_judges_have_no_bash_or_write_tools_and_the_odd_only_turn_and_color_keys_are_dropped():
    for role in ("odd-jd-judge-a", "odd-jd-judge-b"):
        fm = frontmatter(f"agents/{role}.md")
        tools = {t.strip() for t in fm["tools"].split(",")}
        assert {"Read", "Glob", "Grep"} <= tools
        assert not tools & {"Bash", "Edit", "Write", "NotebookEdit", "Agent", "Task"}, role
        assert "maxTurns" not in fm and "color" not in fm and "disallowedTools" not in fm, role
    assert "Bash" in {t.strip() for t in frontmatter("agents/odd-jd-fix.md")["tools"].split(",")}
