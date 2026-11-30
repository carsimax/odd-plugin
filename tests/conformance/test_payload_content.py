"""Payload content checks on the source files (port of the pure text/file asserts in the TS rules-from-cards and always-on-context specs)."""
import re
from pathlib import Path

from odd_claude.installer.claude_md import read_desired_blocks
from odd_claude.installer.placeholders import resolve_placeholders

ROOT = Path(__file__).resolve().parents[2] / "payload"
CARD_RULES = ["odd-delegation.md", "odd-verification.md", "odd-skills.md"]
EXPECTED_IDS = ["identity", "continuity", "protocol", "task-size", "delegation", "language", "safety", "memory", "codegraph"]
VALUES = {"root": "/Users/someone/.odd-claude/current", "data": "/Users/someone/.odd-claude/data"}


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def frontmatter(text: str) -> str:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return m.group(1) if m else ""


def always_on(root: Path = ROOT) -> list[str]:
    return sorted(p.name for p in (root / "rules").glob("*.md") if not re.search(r"^paths:", frontmatter(p.read_text(encoding="utf-8")), re.M))


def blocks(root: Path = ROOT) -> list[dict[str, str]]:
    return read_desired_blocks(str(root), lambda s: resolve_placeholders(s, VALUES))


def block(id_: str) -> str:
    return next((b["text"] for b in blocks() if b["id"] == id_), "")


def has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.M) is not None


def test_cards_dir_gone_and_always_on_rules_are_the_card_rules():
    assert not (ROOT / "cards").exists()
    assert always_on() == sorted(CARD_RULES)


def test_provenance_lives_in_support_not_rules():
    assert not (ROOT / "rules" / "SOURCES.md").exists()
    s = read("support/SOURCES.md")
    assert "Technique sources" in s
    for r in CARD_RULES:
        assert f"rules/{r}" in s, r


def test_delegation_rule():
    s = read("rules/odd-delegation.md")
    for p in ["COORDINATOR in full delegation mode", "no hook blocks edits", "No hook enforces", "Allowed edit surfaces", "Lossless Blocking Prompts", "status: interaction_required", "run_in_background: true"]:
        assert p in s, p
    assert not re.search(r"harness denies|hook denies|PreToolUse", s, re.I)


def test_verification_rule():
    s = read("rules/odd-verification.md")
    for p in ["No hook enforces", "never the writer's conclusions, success claims or summary", "| high |", "--fallback-model"]:
        assert p in s, p


def test_skills_rule():
    s = read("rules/odd-skills.md")
    for p in ["Skills to load before work", "`/systematic-debugging`", "`/receiving-review`"]:
        assert p in s, p


def test_restored_rules():
    d = read("rules/odd-delegation.md")
    for p in [
        "A surface grants no repository authority or prohibited operation.",
        "never end the turn on one: take the next step it names",
        "no per-tool updates",
        "Run the required focused verification before that claim, and retain legitimate post-correction verification. This does not invent a universal full-suite requirement.",
        "general-purpose `Agent` with the same read-only verification constraints, the exact parent-authorized commands",
        "Native-tool-only wording elsewhere never disables this fallback.",
        "keep its configured model",
        "Pass sources already available through task/context when useful",
        "Subagents also run in the background by default.",
    ]:
        assert p in d, p
    assert "per-token" not in d
    v = read("rules/odd-verification.md")
    for p in ["use the existing command path and retain its observed result", "do not pass missing proof", "the next application outcome", "the parent commits when a commit is authorized"]:
        assert p in v, p
    k = read("rules/odd-skills.md")
    assert "the parent continues without project skill injection and reports `skill_resolution: none`" in k
    assert "during normal runtime" in k
    assert "orchestrator rules" in (ROOT.parent / "docs" / "manual.md").read_text(encoding="utf-8").split("\n")[2]


def test_claude_md_block_ids():
    ids = [b["id"] for b in blocks()]
    assert len(set(ids)) == len(ids)
    assert sorted(ids) == sorted(EXPECTED_IDS)
    for f in (ROOT / "claude-md").glob("*.md"):
        assert re.fullmatch(r"\d\d-[a-z0-9][a-z0-9-]*\.md", f.name), f.name


def test_blocks_have_no_unresolved_placeholder_or_cards_pseudo_path():
    for b in blocks():
        assert "${CLAUDE_PLUGIN_" not in b["text"], b["id"]
        assert "<cards>" not in b["text"], b["id"]
    assert "~/.claude/rules/" in block("identity")


def test_odd_tracking_is_path_scoped_and_others_always_on():
    rules = [p.name for p in (ROOT / "rules").glob("*.md")]
    assert "odd-tracking.md" in rules
    for r in (n for n in rules if n != "odd-tracking.md"):
        assert "paths:" not in frontmatter(read(f"rules/{r}")), r
    assert has(r"^\s*-\s*[\"']?odd/tasks/\*\*[\"']?\s*$", frontmatter(read("rules/odd-tracking.md")))


def test_upstream_residue_dropped():
    all_ = "\n".join([*(b["text"] for b in blocks()), read("rules/odd-tracking.md"), read("output-styles/odd.md")])
    assert not re.search(r"gentle.ai", all_, re.I)
    assert "review assess" not in all_
    assert not re.search(r'Never add "?Co-Authored-By', all_, re.I)
    assert "Agent Teams" not in all_


def test_delegation_block():
    d = block("delegation")
    for p in ["Coordinator mode: ON", "Coordinator mode: OFF", "odd-explore", "odd-worker", "odd-verify", "odd-jd-judge-a"]:
        assert p in d, p


def test_protocol_block():
    p = block("protocol")
    for step in ["Authorize", "Explore", "Resolve uncertainty", "Classify", "Track before the first write", "Implement task by task", "Close"]:
        assert f"**{step}.**" in p, step
    for part in ["## Specs", "## Tasks", "## Log", "done when:"]:
        assert part in p, part
    assert "odd/tasks/<feature-name>.md" in p
    line = next((ln for ln in p.split("\n") if ln.startswith("5. **Track before the first write.**")), "")
    assert "dependents" in line
    assert re.search(r"\bask\b", line)
    assert "fix a failed one first" not in line


def test_always_on_blocks_omit_new_skills_and_completion_gate():
    all_ = "\n".join(b["text"] for b in blocks())
    for p in ["systematic-debugging", "receiving-review", "Completion gate", "| Excuse | Answer |", "Never weaken the bar"]:
        assert p not in all_, p


def test_ported_rules_in_blocks():
    t = block("task-size")
    assert "Resumable from the diff" in t and "Risk: item N" in t
    assert "Reply language" in block("language")
    s = block("safety")
    assert "Remote operation authorization" in s and 'isolation: "worktree"' in s
    m = block("memory")
    assert "mem_current_project" in m and "ambiguous_project" in m
    assert re.search(r"Short replies", block("continuity"), re.I)


def test_output_style():
    s = read("output-styles/odd.md")
    fm = frontmatter(s)
    assert has(r"^name: odd$", fm) and has(r"^keep-coding-instructions: true$", fm)
    for h in ["ODD protocol", "Task Size", "Delegation", "Memory Contract", "Safety", "Authorized work continuity", "Identity and Harness"]:
        assert not has(rf"^#+ .*{h}", s), h
    for p in ["Coordinator mode", "odd/tasks/", "<cards>", "I am odd-claude"]:
        assert p not in s, p
    assert not re.search(r"Co-Authored-By", s, re.I)
    assert "neutral/professional Spanish" in s and "Do NOT use voseo" in s and "tú" in s
    for pair in ["tienes, not tenés", "ajustas, not ajustás", "mira, not mirá", "haz, not hacé"]:
        assert pair in s, pair
    assert re.search(r"same language the user writes in|user's current language", s)
    assert not re.search(r"Rioplatense Spanish with voseo", s, re.I)
    assert "Do not use Hola, dale, listo" in s


def test_identity_block_not_duplicated_in_style():
    assert "odd-claude" in block("identity")
    assert re.search(r"senior architect", block("identity"), re.I)


def test_mutation_missing_phrase_is_detected(tmp_path):
    # Representative mutation: the card-rule file set check fails when a path-less extra rule appears.
    (tmp_path / "rules").mkdir()
    for r in CARD_RULES + ["extra.md"]:
        (tmp_path / "rules" / r).write_text("no frontmatter\n", encoding="utf-8")
    assert always_on(tmp_path) != sorted(CARD_RULES)


def _always_on_text() -> str:
    files = ["output-styles/odd.md", "rules/odd-delegation.md", "rules/odd-verification.md", "rules/odd-skills.md"]
    return "\n".join([*(b["text"] for b in blocks()), *(read(f) for f in files)])


def test_dedup_kept_rules_have_an_always_on_copy():
    t = _always_on_text()
    for p in ["delegate long suites and builds", "including failures", "an unclear or failed assessment", "as rarely as possible", "a native tier", "On any reference to past work"]:
        assert p in t, p
    assert "Verify technical claims before stating them" in read("output-styles/odd.md")
    assert "ON (default)" in block("identity")
    assert "inline by default" not in t
    assert "one feature that names a high-risk item" in read("rules/odd-verification.md")
