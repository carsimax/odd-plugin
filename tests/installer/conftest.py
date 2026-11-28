"""Every installer test runs against a sandbox HOME, CLAUDE_CONFIG_DIR and ODD_CLAUDE_HOME under tmp_path; never the real ones."""
import pytest


@pytest.fixture(autouse=True)
def sandbox_env(tmp_path, monkeypatch):
    sb = tmp_path / "_sandbox"
    for k, sub in (("HOME", "home"), ("CLAUDE_CONFIG_DIR", "home/.claude"), ("ODD_CLAUDE_HOME", "home/.odd-claude")):
        monkeypatch.setenv(k, str(sb / sub))
    for k in ("ODD_CLAUDE_DATA", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.delenv(k, raising=False)
