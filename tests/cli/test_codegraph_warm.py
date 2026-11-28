"""The codegraph-warm CLI: without a cwd argument it does nothing and exits 0 (v9); the warm-up logic is tested in tests/lib/test_codegraph.py."""
import os
import subprocess
import sys

from cli.clikit import base_env
from lib.conftest import SRC


def test_no_argument_exits_0_silently(tmp_path):
    r = subprocess.run([sys.executable, "-m", "odd_claude.cli.codegraph_warm"], capture_output=True, text=True, env={**base_env(tmp_path), "PYTHONPATH": str(SRC)}, timeout=60)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert os.listdir(tmp_path) == []
