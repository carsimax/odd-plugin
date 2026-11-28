"""claude.ai sync settings (port of v9 installer/claude-ai.ts). Account-independent keys; each option true = disable that sync."""
from .managed_settings import SettingsChange

ClaudeAiOptions = dict[str, bool]

CLAUDE_AI_DEFAULTS: ClaudeAiOptions = {"connectors": True, "skills": True, "plugins": True}


def claude_ai_changes(options: ClaudeAiOptions = CLAUDE_AI_DEFAULTS) -> list[SettingsChange]:
    out: list[SettingsChange] = []
    if options["connectors"]:
        out.append({"path": ["disableClaudeAiConnectors"], "value": True})
    if options["skills"]:
        out.append({"path": ["syncClaudeAiSkills"], "value": False})
    if options["plugins"]:
        out.append({"path": ["syncClaudeAiPlugins"], "value": False})
    return out
