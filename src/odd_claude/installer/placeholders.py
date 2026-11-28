"""Claude Code substituted these inside plugin files; the global install resolves them to absolute paths (port of v9 installer/placeholders.ts)."""
from collections.abc import Mapping


def resolve_placeholders(text: str, values: Mapping[str, str]) -> str:
    """`values["root"]` replaces ${CLAUDE_PLUGIN_ROOT} (<oddHome>/current), `values["data"]` replaces ${CLAUDE_PLUGIN_DATA} (the data dir)."""
    return text.replace("${CLAUDE_PLUGIN_ROOT}", values["root"]).replace("${CLAUDE_PLUGIN_DATA}", values["data"])
