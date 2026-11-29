"""S3 exit criterion: "v9 to v10 migration then rollback to v9 leaves a working v9."
A sandbox HOME gets a fake v9 layout (a staged version dir with placeholder `dist/` files, the v9 hook shape in settings, the v9 `odd-review`
registration, a data dir), then the Python install from a local source copy over it, then a rollback to the v9 version. Nothing runs node. The
`claude` CLI is the recording fake of test_e2e (never the real one). Skipped without uv."""
import json
import os
import shutil

import pytest

from installer.test_e2e import Sandbox, make_checkout, tree
from odd_claude.installer.hooks_config import build_hook_entries, merge_hooks
from odd_claude.installer.managed_settings import write_odd_state
from odd_claude.lib.profiles import use_profile
from odd_claude.lib.state import StateOptions

V9_VERSION = "9.2.0"

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed for the source install")


def seed_v9(sb: Sandbox, source: str, user: dict) -> None:
    """What a v9 install leaves behind, written by hand: the staged version dir, `current`, v9-shaped hooks, the `odd-review` registration and the data dir."""
    v = os.path.join(sb.odd_home, "versions", V9_VERSION)
    for rel, text in (("package.json", json.dumps({"version": V9_VERSION})), ("dist/hooks/run.js", "// v9\n"), ("dist/mcp/review-server.js", "// v9\n")):
        os.makedirs(os.path.dirname(os.path.join(v, rel)), exist_ok=True)
        with open(os.path.join(v, rel), "w") as f:
            f.write(text)
    shutil.copytree(os.path.join(source, "payload", "hooks"), os.path.join(v, "hooks"))  # a v9 version dir carries hooks/hooks.json
    os.symlink(f"versions/{V9_VERSION}", os.path.join(sb.odd_home, "current"))
    use_profile("balanced", StateOptions(data_dir=os.path.join(sb.odd_home, "data")))  # the profiles state v9 wrote
    current = os.path.join(sb.odd_home, "current")
    settings = merge_hooks(user, build_hook_entries(os.path.join(source, "payload"), None, None, shape="v9"))
    settings = {**settings, "hooks": {e: [{**g, "hooks": [{**h, "command": h["command"].replace(os.path.join(source, "payload"), current)} for h in g["hooks"]]} for g in gs] for e, gs in settings["hooks"].items()}}
    with open(os.path.join(sb.claude_dir, "settings.json"), "w") as f:
        f.write(json.dumps({**settings, "outputStyle": "odd"}, indent=2) + "\n")
    with open(sb.claude_state, "w") as f:
        json.dump({"odd-review": ["node", f"{current}/dist/mcp/review-server.js"], "codegraph": ["codegraph", "serve", "--mcp"]}, f)
    write_odd_state(os.path.join(sb.odd_home, "settings-state.json"), {"mcp": {"added": ["odd-review", "codegraph"]}})  # v9 recorded what it registered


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

    # 1. a v9 layout
    seed_v9(sb, source, user)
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
