"""S3 exit criterion: "v9 to v10 migration then rollback to v9 leaves a working v9."
A sandbox HOME gets a real v9 install (the compiled v9 installer in plugins/odd-claude/dist, `--no-deps`), then the Python install from a local source copy over it, then a rollback to the v9
version. The `claude` CLI is the recording fake of test_e2e (never the real one). Skipped without node, the compiled v9 dist, or uv."""
import json
import os
import shutil
import subprocess

import pytest

from installer.test_e2e import PAYLOAD, Sandbox, make_checkout, tree
from lib.v9_oracle import DIST

V9_BIN = str(DIST / "installer" / "bin.js")
V9_VERSION = json.load(open(os.path.join(PAYLOAD, "package.json")))["version"]

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("uv") is None or not os.path.exists(V9_BIN) or not (DIST / "hooks" / "run.js").exists(),
    reason="needs node, uv and the compiled v9 (npm run build in plugins/odd-claude)",
)


def v9(sb: Sandbox, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["node", V9_BIN, *args], capture_output=True, text=True, env={k: v for k, v in sb.env.items() if k != "PYTHONPATH"}, timeout=300)


def registry(sb: Sandbox) -> dict:
    with open(sb.claude_state) as f:
        return json.load(f)


def hooks_of(sb: Sandbox) -> dict:
    return sb.settings()["hooks"]


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    return make_checkout(tmp_path_factory.mktemp("migration-src"), "v10", "10.0.0")


def test_v9_install_then_v10_install_over_it_then_rollback_to_v9_leaves_a_working_v9(tmp_path, source):
    sb = Sandbox(str(tmp_path))
    user = {"theme": "dark", "permissions": {"allow": ["Bash(ls:*)"]}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign"}]}]}}
    with open(os.path.join(sb.claude_dir, "settings.json"), "w") as f:
        f.write(json.dumps(user, indent=2) + "\n")

    # 1. a real v9 install
    r = v9(sb, "install", "--source", PAYLOAD, "--yes", "--no-deps", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sb.current() == V9_VERSION
    v9_hooks, v9_registry, v9_settings = hooks_of(sb), registry(sb), sb.settings()
    v9_data = tree(os.path.join(sb.odd_home, "data"))
    v9_version_dir = tree(os.path.join(sb.odd_home, "versions", V9_VERSION))
    assert v9_data, "v9 wrote its data dir (profiles state)"
    assert all("dist/hooks/run.js" in h["command"] for gs in v9_hooks.values() for g in gs for h in g["hooks"] if "foreign" not in h["command"])
    assert v9_registry["odd-review"][0] == "node"

    # 2. the Python install over it
    r = sb.installer("install", "--source", source, "--yes", "--no-deps", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (json.loads(r.stdout)["ok"], sb.current()) == (True, "10.0.0")
    assert tree(os.path.join(sb.odd_home, "versions", V9_VERSION)) == v9_version_dir, "versions/<v9> is kept as it was"
    assert tree(os.path.join(sb.odd_home, "data")) == v9_data, "the v9 data dir is read by v10 and left unchanged"
    py = os.path.join(sb.odd_home, "current", "venv", "bin", "python")
    assert all(h["command"].startswith(f'"{py}" -m odd_claude.hooks.run ') for gs in hooks_of(sb).values() for g in gs for h in g["hooks"] if "foreign" not in h["command"])
    assert registry(sb)["odd-review"] == [py, "-m", "odd_claude.mcp.review_server"]
    manifest = json.load(open(os.path.join(sb.odd_home, "manifest.json")))
    assert (manifest["version"], manifest["oddVersion"]) == (1, "10.0.0")

    # 3. the rollback to v9
    r = sb.installer("rollback", "--to", V9_VERSION, "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sb.current() == V9_VERSION
    assert hooks_of(sb) == v9_hooks, "hooks are what v9 wrote"
    assert registry(sb) == v9_registry, "the odd-review registration is what v9 wrote"
    assert sb.settings()["outputStyle"] == v9_settings["outputStyle"] and sb.settings()["permissions"] == user["permissions"]
    assert tree(os.path.join(sb.odd_home, "versions", V9_VERSION)) == v9_version_dir
    assert tree(os.path.join(sb.odd_home, "data")) == v9_data
    hook = subprocess.run(["node", os.path.join(sb.odd_home, "current", "dist", "hooks", "run.js"), "SessionStart"], input="{}", capture_output=True, text=True, env=sb.env, timeout=60)
    assert hook.returncode == 0, hook.stderr
    dry = v9(sb, "uninstall", "--dry-run", "--json")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    doc = json.loads(dry.stdout)
    assert doc["ok"] is True and [s for s in doc["steps"] if s["status"] == "failed"] == []

    # v9 itself can finish the job
    assert v9(sb, "uninstall", "--purge", "--json").returncode == 0
    assert registry(sb) == {}
