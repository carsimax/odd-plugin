"""T1 / S3: ODD text and defaults match upstream gentle-shell (the plan step removed, ask-on-risk, owner rule, sections, agent routing)."""
import re
from pathlib import Path

from odd_claude.lib.profiles import PRESETS, PROFILE_EFFORTS, PROFILE_ROLES

ROOT = Path(__file__).resolve().parents[2]
PAYLOAD = ROOT / "payload"


def read(rel: str) -> str:
    return (PAYLOAD / rel).read_text(encoding="utf-8")


def test_plan_check_is_gone_from_payload_src_and_tests():
    needle = "plan" + "-check"  # built so this file is not its own hit
    hits = [str(p.relative_to(ROOT)) for d in ("payload", "src", "tests") for p in (ROOT / d).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and needle in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []
    assert not (PAYLOAD / "agents" / ("odd-" + needle + ".md")).exists()


def test_ask_on_risk_is_the_delivery_default_and_single_pr_is_not():
    tracking, protocol = read("rules/odd-tracking.md"), read("claude-md/03-protocol.md")
    assert "`ask-on-risk` (default), `auto-chain`, `single-pr`, or `exception-ok`" in tracking
    assert "Delivery defaults to `ask-on-risk`" in protocol
    for text in (tracking, protocol):
        assert not re.search(r"`single-pr`\s*\(default\)|defaults to `single-pr`", text)


def test_owner_rule_is_verbatim_in_the_verification_rule():
    owner = ("A worker-local stop (same cause after a real fix, no new hypothesis) ends its cycle, not the unit. You diagnose, not the user: "
             "fix inline only if small and clear; else launch a bounded writer with the cause and new hypothesis. Never repeat or reset. "
             "Without a new route, the unit stays blocked.")
    assert owner in read("rules/odd-verification.md")


def test_upstream_sections_exist_and_triggers_follow_upstream_numbering():
    md = "\n".join(p.read_text(encoding="utf-8") for p in (PAYLOAD / "claude-md").glob("*.md"))
    for heading in ("### Mental Model", "### Work Routing Ladder", "### Canonical Lightweight Workflows"):
        assert heading in md, heading
    deleg = read("claude-md/05-delegation.md")
    assert "Context backstop**: at approximately 150k" not in deleg  # no longer a numbered trigger
    mapping = re.search(r"^2\. \*\*Evidence budget / Mapping\*\*.*?(?=^3\. )", deleg, re.M | re.S)
    assert mapping and "150k parent-context" in mapping.group(0)
    assert not re.search(r"^7\. ", deleg, re.M)


def test_default_coordinator_text_is_organic():
    assert "Default is OFF (organic)" in read("claude-md/05-delegation.md")
    assert "Default is ON" not in read("claude-md/05-delegation.md")


def _frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r"^(\w+):\s*(.+)$", m.group(1), re.M)) if m else {}


def test_agent_frontmatter_model_and_effort_follow_the_balanced_profile_rendering_rule():
    """Upstream renders `model: {{CLAUDE_MODEL}}` and the effort line per role at install time; odd's installer does the same from the active
    profile, so the static payload may carry only a model equal to balanced and never a static effort."""
    for role in PROFILE_ROLES:
        fm = _frontmatter(read(f"agents/{role}.md"))
        assert "effort" not in fm, role
        if "model" in fm:
            assert fm["model"] == PRESETS["balanced"][role].model, role
    assert all(PRESETS["balanced"][r].effort in PROFILE_EFFORTS for r in PROFILE_ROLES)

