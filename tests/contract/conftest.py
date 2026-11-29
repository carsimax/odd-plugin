"""harness.CLEAN_ENV is copied from os.environ at import time, before the root autouse scrub runs; scrub it too."""
import pytest

from . import harness


@pytest.fixture(autouse=True)
def _scrub_clean_env(monkeypatch):
    for k in ("ODD_CLAUDE_DATA", "CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_HOME", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delitem(harness.CLEAN_ENV, k, raising=False)
