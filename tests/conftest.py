"""Tests never inherit the caller's odd-claude or Claude Code location variables."""
import pytest


@pytest.fixture(autouse=True)
def _scrub_location_env(monkeypatch):
    for k in ("ODD_CLAUDE_DATA", "CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(k, raising=False)
