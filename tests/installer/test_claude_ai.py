"""Port of v9 installer/claude-ai.spec.ts."""
from odd_claude.installer.claude_ai import CLAUDE_AI_DEFAULTS, claude_ai_changes


def test_defaults_disable_all_three_syncs():
    assert CLAUDE_AI_DEFAULTS == {"connectors": True, "skills": True, "plugins": True}
    assert claude_ai_changes(CLAUDE_AI_DEFAULTS) == [
        {"path": ["disableClaudeAiConnectors"], "value": True},
        {"path": ["syncClaudeAiSkills"], "value": False},
        {"path": ["syncClaudeAiPlugins"], "value": False},
    ]
    assert claude_ai_changes() == claude_ai_changes(CLAUDE_AI_DEFAULTS)


def test_each_option_selects_only_its_own_key():
    assert claude_ai_changes({"connectors": False, "skills": True, "plugins": False}) == [{"path": ["syncClaudeAiSkills"], "value": False}]
    assert claude_ai_changes({"connectors": True, "skills": False, "plugins": False}) == [{"path": ["disableClaudeAiConnectors"], "value": True}]
    assert claude_ai_changes({"connectors": False, "skills": False, "plugins": True}) == [{"path": ["syncClaudeAiPlugins"], "value": False}]
    assert claude_ai_changes({"connectors": False, "skills": False, "plugins": False}) == []
