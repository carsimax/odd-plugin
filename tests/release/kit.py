"""Shared helpers: the release scripts copied into a temp layout `<root>/scripts/`, run with the real interpreter, `uv` faked on PATH when asked."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

FAKE_UV = """#!/bin/sh
# fake `uv build --wheel --out-dir <d> <root>`: writes a wheel named for $FAKE_WHEEL_VERSION; FAKE_UV_FAIL makes it fail
[ -z "${FAKE_UV_FAIL:-}" ] || { echo "uv exploded" >&2; exit 3; }
while [ $# -gt 0 ]; do [ "$1" = "--out-dir" ] && out="$2"; shift; done
mkdir -p "$out"
printf 'wheel bytes' > "$out/odd_claude-${FAKE_WHEEL_VERSION}-py3-none-any.whl"
"""


def put(root: Path, rel: str, body: str, mode: int = 0o644) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    p.chmod(mode)
    return p


def make_layout(base: Path, scripts=("release_payload.py", "bump_version.py")) -> Path:
    """`<base>/repo/scripts/<script>` copies, a small fake payload under `plugins/odd-claude/`, and a pyproject."""
    root = base / "repo"
    for s in scripts:
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / "scripts" / s, root / "scripts" / s)
    plugin = root / "plugins" / "odd-claude"
    put(plugin, "agents/odd-worker.md", "worker ${CLAUDE_PLUGIN_ROOT}\n")
    put(plugin, "support/a/b.md", "doc\n")
    put(plugin, "hooks/run.sh", "#!/bin/sh\n", 0o755)
    put(plugin, "node_modules/x/index.js", "never shipped\n")
    put(plugin, "src/not-shipped.ts", "x\n")
    put(root, "pyproject.toml", '[project]\nname = "odd-claude"\nversion = "5.3.0"\n')
    return root


def fake_uv_bin(base: Path) -> Path:
    d = base / "fakebin"
    put(d, "uv", FAKE_UV, 0o755)
    return d


def run_script(root: Path, script: str, args: list[str], fakebin: Path | None = None, **env) -> subprocess.CompletedProcess:
    path = f"{fakebin}:" if fakebin else ""
    e = {"PATH": f"{path}/usr/bin:/bin", "HOME": str(root), "FAKE_WHEEL_VERSION": "1.0.0", **env}
    return subprocess.run([sys.executable, str(root / "scripts" / script), *args], capture_output=True, text=True, env=e, cwd=root)
