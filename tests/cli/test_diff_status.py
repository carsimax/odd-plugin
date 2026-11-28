"""Differential: `python -m odd_claude.cli.status` against `node dist/cli/status.js` on sandbox state. The plugin version is read from package.json (v9) and
pyproject.toml (Python), so each side's own version is masked."""
import json

import pytest
from odd_claude.lib.state import StateOptions, update_session_state
from odd_claude.lib.version import plugin_version

from cli.clikit import ROOT, base_env, needs_v9_cli, run_py, run_v9

pytestmark = needs_v9_cli
V9_VERSION = json.loads((ROOT / "plugins" / "odd-claude" / "package.json").read_text())["version"]


@pytest.fixture
def world(tmp_path):
    data = tmp_path / "data"
    update_session_state("good", lambda s: {**s, "subagents": [{"id": "a1", "type": "odd-worker", "startedAt": 1000}], "exploration": {"lookups": 3, "bytes": 10, "notified": False}}, StateOptions(data_dir=str(data)))
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "node /x/dist/hooks/run.js Stop"}]}], "Other": []}}))
    return tmp_path, data, {**base_env(tmp_path), "CLAUDE_CONFIG_DIR": str(cfg)}


def compare(base, argv, env):
    a, b = run_v9("status", argv, env), run_py("status", argv, env)
    norm = lambda r, v: (r.returncode, r.stdout.replace(v, "<V>").replace(str(base), "<S>"), r.stderr)  # noqa: E731
    assert norm(a, V9_VERSION) == norm(b, plugin_version()), f"{argv}: v9 {a.stdout!r} / py {b.stdout!r}"


ARGVS = [[], ["--json"], ["--session", "good"], ["--json", "--session", "good"], ["--session", "unknown"], ["--json", "--session", "unknown"], ["--bogus"], ["--help"], ["--session"]]


@pytest.mark.parametrize("argv", ARGVS, ids=lambda a: " ".join(a) or "no-args")
def test_matches_v9(world, argv):
    base, data, env = world
    compare(base, [*argv, "--data-dir", str(data)], env)


def test_environment_session_and_data_dir_match_v9(world):
    base, data, env = world
    compare(base, ["--json"], {**env, "ODD_CLAUDE_DATA": str(data), "CLAUDE_SESSION_ID": "good"})
    compare(base, [], {**env, "ODD_CLAUDE_DATA": str(base / "empty")})
