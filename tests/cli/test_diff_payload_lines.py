"""Regression for the Phase 5 payload rewrite: each `odd-claude <cmd> ...` line of the skills and `rules/odd-tracking.md` answers like the v9
`node dist/cli/<cmd>.js ...` line it replaced (exit code, stdout, stderr, resulting files). Each side runs in its own sandbox (HOME, TMPDIR, data dir,
cwd under tmp_path), stdin closed, the real ~/.claude and ~/.odd-claude never touched. `status` and `doctor` differ by declared design (own diff tests)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cli.clikit import V9_CLI_DIR, needs_v9_cli
from cli.test_diff_setup import SAMPLE, norm, norm_snapshot
from lib.conftest import SRC, norm_prog

pytestmark = needs_v9_cli

SESSION = ["--session", "abc"]
CASES = [
    ["background-subagents"], ["background-subagents", "--action", "enable"],
    ["coordinator"], ["coordinator", "--action", "on"],
    ["profiles", "show"], ["profiles", "list"], ["profiles", "set", "odd-worker", "sonnet", "high"],
    ["scratch", *SESSION], ["stats", *SESSION], ["retro", *SESSION],
    ["setup"], ["setup", "--deny-profile", "install"], ["setup", "--restore"],
    ["tasks"],
]


def sandbox(base: Path, side: str) -> Path:
    root = Path(os.path.realpath(base)) / side
    for d in ("home/.claude", "tmp", "data", "cwd"):
        (root / d).mkdir(parents=True)
    (root / "home" / ".claude" / "settings.json").write_text(SAMPLE)
    return root


def run(side: str, root: Path, argv: list[str]):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(root / "home"), "TMPDIR": str(root / "tmp"), "GIT_CONFIG_NOSYSTEM": "1", "PYTHONPATH": str(SRC)}
    cmd = ["node", str(V9_CLI_DIR / f"{argv[0]}.js")] if side == "v9" else [sys.executable, "-m", "odd_claude.cli.main", argv[0]]
    return subprocess.run([*cmd, *argv[1:], "--data-dir", str(root / "data")], capture_output=True, text=True, encoding="utf-8", env=env, cwd=root / "cwd", stdin=subprocess.DEVNULL, timeout=60)


@pytest.mark.parametrize("argv", CASES, ids=" ".join)
def test_a_rewritten_payload_line_answers_like_the_v9_line(tmp_path, argv):
    roots = {s: sandbox(tmp_path, s) for s in ("v9", "py")}
    res = {s: run(s, roots[s], argv) for s in roots}
    out = {s: (r.returncode, norm_prog(norm(r.stdout, roots[s])), norm_prog(norm(r.stderr, roots[s]))) for s, r in res.items()}
    assert out["v9"] == out["py"]
    assert norm_snapshot(roots["v9"]) == norm_snapshot(roots["py"])
