"""S2: a checkout's payload is `<repo>/payload`; `odd-claude install --source <repo>` stages every PAYLOAD_ITEMS entry, in a sandbox HOME."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from odd_claude.installer.payload import PAYLOAD_ITEMS

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed for the source install")

FAKE_CLAUDE = "#!/bin/sh\nexit 0\n"


def test_install_from_a_checkout_stages_every_payload_item(tmp_path):
    for item in PAYLOAD_ITEMS:
        assert (REPO / "payload" / item).exists(), item
    home = tmp_path / "home"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "claude").write_text(FAKE_CLAUDE)
    (fake / "claude").chmod(0o755)
    env = {
        **{k: v for k, v in os.environ.items() if k.startswith("UV_")},
        "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "ODD_CLAUDE_HOME": str(home / ".odd-claude"),
        "PYTHONPATH": str(REPO / "src"),
    }
    (home / ".claude").mkdir(parents=True)
    r = subprocess.run([sys.executable, "-m", "odd_claude.installer", "install", "--source", str(REPO), "--yes", "--no-deps", "--json"], capture_output=True, text=True, env=env, timeout=900)
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads(r.stdout)
    assert doc["ok"] is True
    current = home / ".odd-claude" / "current"
    for item in PAYLOAD_ITEMS:
        assert (current / item).exists(), item
