"""S2 exit criterion: in a sandbox HOME, install (from source with a real `uv`) -> update (a newer release served by a fake `gh`) -> rollback -> uninstall --purge, each through
`python -m odd_claude.installer`, each exiting 0; the purge leaves the sandbox `~/.claude` as it was and `~/.odd-claude` gone.
Everything lives under tmp_path: HOME, CLAUDE_CONFIG_DIR, ODD_CLAUDE_HOME, the uv cache. The `claude` CLI is a recording fake (never the real one) and `gh` a fake that serves local files;
the only real tools are `uv` (builds the wheel from a local copy of the source, installs it plus pydantic into the venv) and `tar`. Skipped when `uv` is missing."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from odd_claude.installer.release import CHECKSUMS_ASSET, payload_asset, payload_top_dir, wheel_asset
from odd_claude.installer.manifest import sha256

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(REPO, "src")
PAYLOAD = os.path.join(REPO, "payload")
PAYLOAD_ITEMS = ("agents", "workflows", "skills", "claude-md", "rules", "output-styles", "support", "hooks", "statusline")

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed for the source install")

FAKE_CLAUDE = r'''#!{python}
import json, os, sys
a = sys.argv[1:]
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as f:
    f.write(json.dumps(a) + "\n")
state = os.environ["FAKE_CLAUDE_STATE"]
reg = json.load(open(state)) if os.path.exists(state) else {{}}
def save():
    json.dump(reg, open(state, "w"))
if a[:1] == ["--version"]:
    print("2.0.0 (Claude Code)")
elif a[:2] == ["plugin", "list"] or a[:3] == ["plugin", "marketplace", "list"]:
    print("[]")
elif a[:2] == ["mcp", "get"]:
    if a[2] in reg:
        print(a[2] + ":\n  Scope: User")
    else:
        sys.stderr.write("No MCP server named " + a[2] + " found\n")
        sys.exit(1)
elif a[:2] == ["mcp", "list"]:
    for k, v in reg.items():
        print(k + ": " + " ".join(v) + " - Connected")
elif a[:2] == ["mcp", "add"]:
    reg[a[4]] = a[a.index("--") + 1:]
    save()
elif a[:2] == ["mcp", "remove"]:
    if a[-1] not in reg:
        sys.stderr.write("No MCP server named " + a[-1] + " found\n")
        sys.exit(1)
    del reg[a[-1]]
    save()
else:
    sys.stderr.write("fake claude: unsupported " + " ".join(a) + "\n")
    sys.exit(1)
'''

FAKE_GH = r'''#!{python}
import json, os, shutil, sys
a = sys.argv[1:]
d = os.environ["FAKE_GH_DIR"]
with open(os.path.join(os.environ["FAKE_GH_LOG"]), "a") as f:
    f.write(json.dumps(a) + "\n")
if a[:1] == ["--version"] or a[:2] == ["auth", "status"]:
    print("gh fake")
elif a[:2] == ["release", "view"]:
    v = open(os.path.join(d, "VERSION")).read().strip()
    print(json.dumps({{"tagName": "v" + v, "assets": [{{"name": n}} for n in sorted(os.listdir(d)) if n != "VERSION"]}}))
elif a[:2] == ["release", "download"]:
    dest = a[a.index("-D") + 1]
    os.makedirs(dest, exist_ok=True)
    for i, x in enumerate(a):
        if x == "-p":
            shutil.copy(os.path.join(d, a[i + 1]), dest)
else:
    sys.stderr.write("fake gh: unsupported " + " ".join(a) + "\n")
    sys.exit(1)
'''


def uv_env():
    return {k: v for k, v in os.environ.items() if k.startswith("UV_")}


def make_checkout(base, name: str, version: str) -> str:
    """A local copy of the v10 source (`pyproject.toml`, `src/odd_claude`, the payload under `payload/`) at `version`, so `--source` builds a real wheel without touching the repository."""
    root = os.path.join(str(base), name)
    os.makedirs(os.path.join(root, "src"))
    with open(os.path.join(REPO, "pyproject.toml"), encoding="utf-8") as f:
        text = f.read()
    with open(os.path.join(root, "pyproject.toml"), "w", encoding="utf-8") as f:
        f.write(re.sub(r'^version = ".*"$', f'version = "{version}"', text, count=1, flags=re.M))
    shutil.copytree(os.path.join(SRC, "odd_claude"), os.path.join(root, "src", "odd_claude"), ignore=shutil.ignore_patterns("__pycache__"))
    for item in PAYLOAD_ITEMS:
        shutil.copytree(os.path.join(PAYLOAD, item), os.path.join(root, "payload", item))
    return root


def make_release_dir(base, checkout: str, version: str) -> str:
    """Release assets for `checkout`: a real wheel (`uv build --wheel`), the payload tarball and checksums.txt, plus the VERSION file the fake gh reads."""
    d = os.path.join(str(base), f"release-{version}")
    stage = os.path.join(str(base), f"stage-{version}", payload_top_dir(version))
    os.makedirs(stage)
    os.makedirs(d)
    for item in PAYLOAD_ITEMS:
        shutil.copytree(os.path.join(checkout, "payload", item), os.path.join(stage, item))
    subprocess.run(["tar", "-czf", os.path.join(d, payload_asset(version)), "-C", os.path.dirname(stage), payload_top_dir(version)], check=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", d, checkout], check=True, capture_output=True, env={**os.environ, "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", "")} if os.environ.get("UV_CACHE_DIR") else None)
    assert os.path.exists(os.path.join(d, wheel_asset(version)))
    with open(os.path.join(d, CHECKSUMS_ASSET), "w") as f:
        for n in (payload_asset(version), wheel_asset(version)):
            f.write(f"{sha256(open(os.path.join(d, n), 'rb').read())}  {n}\n")
    with open(os.path.join(d, "VERSION"), "w") as f:
        f.write(version + "\n")
    return d


class Sandbox:
    """HOME, CLAUDE_CONFIG_DIR, ODD_CLAUDE_HOME and the uv cache under `root`; PATH has the fake claude and gh first and no real claude."""

    def __init__(self, root: str) -> None:
        self.root = root
        self.home = os.path.join(root, "home")
        self.claude_dir = os.path.join(self.home, ".claude")
        self.odd_home = os.path.join(self.home, ".odd-claude")
        self.bin = os.path.join(root, "bin")
        self.gh_dir = os.path.join(root, "gh-release")
        self.claude_log = os.path.join(root, "claude.log")
        self.gh_log = os.path.join(root, "gh.log")
        self.claude_state = os.path.join(root, "claude-state.json")
        for d in (self.home, self.claude_dir, self.bin, self.gh_dir):
            os.makedirs(d, exist_ok=True)
        for name, body in (("claude", FAKE_CLAUDE), ("gh", FAKE_GH)):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write(body.format(python=sys.executable))
            os.chmod(p, 0o755)
        path = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not os.path.exists(os.path.join(d, "claude"))]
        self.env = {
            "HOME": self.home, "CLAUDE_CONFIG_DIR": self.claude_dir, "ODD_CLAUDE_HOME": self.odd_home, "PATH": os.pathsep.join([self.bin, *path]),
            "PYTHONPATH": SRC, "FAKE_CLAUDE_LOG": self.claude_log, "FAKE_CLAUDE_STATE": self.claude_state, "FAKE_GH_DIR": self.gh_dir, "FAKE_GH_LOG": self.gh_log,
            "UV_CACHE_DIR": os.path.join(root, "uv-cache"), **{k: v for k, v in uv_env().items() if k != "UV_CACHE_DIR"},
        }

    def serve(self, release_dir: str) -> None:
        shutil.rmtree(self.gh_dir)
        shutil.copytree(release_dir, self.gh_dir)

    def installer(self, *args: str, timeout: int = 900) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "odd_claude.installer", *args], capture_output=True, text=True, env=self.env, timeout=timeout)

    def claude_calls(self) -> list[list[str]]:
        return [json.loads(line) for line in open(self.claude_log)] if os.path.exists(self.claude_log) else []

    def current(self) -> str:
        return os.path.basename(os.readlink(os.path.join(self.odd_home, "current")))

    def settings(self) -> dict:
        with open(os.path.join(self.claude_dir, "settings.json"), encoding="utf-8") as f:
            return json.load(f)


def tree(d: str) -> dict[str, str | None]:
    """Every file (content) and directory (None) under `d`, relative."""
    out: dict[str, str | None] = {}
    for base, dirs, files in os.walk(d):
        for n in dirs:
            out[os.path.relpath(os.path.join(base, n), d) + "/"] = None
        for n in files:
            p = os.path.join(base, n)
            out[os.path.relpath(p, d)] = "-> " + os.readlink(p) if os.path.islink(p) else open(p, "rb").read().decode("utf-8", "replace")
    return out


USER_SETTINGS = {
    "theme": "dark",
    "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Bash(rm:*)"]},
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign-stop"}]}]},
    "mcpServers": {"mine": {"command": "my-server"}},
    "enabledPlugins": {"someone@market": True},
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("e2e-src")
    first = make_checkout(base, "v10-first", "10.0.0")
    second = make_checkout(base, "v10-second", "10.0.1")
    return first, second, make_release_dir(base, second, "10.0.1")


def test_install_update_rollback_uninstall_purge_in_a_sandbox_home(tmp_path, built):
    first, _, release = built
    sb = Sandbox(str(tmp_path))
    with open(os.path.join(sb.claude_dir, "settings.json"), "w") as f:
        f.write(json.dumps(USER_SETTINGS, indent=2) + "\n")
    os.makedirs(os.path.join(sb.claude_dir, "agents"))
    with open(os.path.join(sb.claude_dir, "agents", "mine.md"), "w") as f:
        f.write("my own agent\n")
    before = tree(sb.claude_dir)
    sb.serve(release)

    r = sb.installer("install", "--source", first, "--yes", "--no-deps", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads(r.stdout)
    assert (doc["ok"], doc["version"]) == (True, "10.0.0") and [s["status"] for s in doc["steps"] if s["status"] == "failed"] == []
    assert sb.current() == "10.0.0"
    py = os.path.join(sb.odd_home, "current", "venv", "bin", "python")
    assert os.path.exists(py)
    hook = subprocess.run([py, "-m", "odd_claude.hooks.run", "SessionStart"], input="{}", capture_output=True, text=True, env={**sb.env, "PYTHONPATH": ""})
    assert hook.returncode == 0, hook.stderr
    cmds = {h["command"] for gs in sb.settings()["hooks"].values() for g in gs for h in g["hooks"]}
    assert cmds
    assert all(c.startswith(f'"{os.path.join(sb.odd_home, "current")}/venv/bin/python" -m odd_claude.hooks.run ') for c in cmds if "foreign" not in c)
    assert ["mcp", "add", "-s", "user", "odd-review", "--", os.path.join(sb.odd_home, "current", "venv", "bin", "python"), "-m", "odd_claude.mcp.review_server"] in sb.claude_calls()

    r = sb.installer("update", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads(r.stdout)
    assert (doc["ok"], doc["version"]) == (True, "10.0.1")
    assert [s["id"] for s in doc["steps"]] == ["update", "hooks", "mcp", "extras"], "re-applied through the new version's venv python"
    assert sb.current() == "10.0.1"
    assert os.path.exists(os.path.join(sb.odd_home, "versions", "10.0.1", "venv", "bin", "python")) and os.path.isdir(os.path.join(sb.odd_home, "versions", "10.0.0"))

    r = sb.installer("rollback", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sb.current() == "10.0.0"
    assert any("10.0.0/venv" in c or "current/venv" in c for gs in sb.settings()["hooks"].values() for g in gs for h in g["hooks"] for c in [h["command"]])

    r = sb.installer("uninstall", "--purge", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["ok"] is True
    assert not os.path.exists(sb.odd_home)
    assert tree(sb.claude_dir) == before
    assert json.load(open(sb.claude_state)) == {}, "every MCP server we registered was removed"
