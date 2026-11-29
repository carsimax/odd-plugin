"""Black-box tests of the release scripts (release-payload, bump-version): scripts/release_payload.py and scripts/bump_version.py copied
into a temp repo layout, `uv` faked on PATH (no real build, no network). The payload dir inside the temp layout is the same relative
dir the real repo keeps it in, derived from `module_root()` (never a literal path)."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .impl import PLUGIN_ROOT, REPO_ROOT, entry

PAYLOAD_REL = PLUGIN_ROOT.relative_to(REPO_ROOT)

FAKE_UV = '#!/bin/sh\n[ -z "${FAKE_UV_FAIL:-}" ] || { echo "uv exploded" >&2; exit 3; }\nwhile [ $# -gt 0 ]; do [ "$1" = "--out-dir" ] && out="$2"; shift; done\nmkdir -p "$out"\nprintf wheel > "$out/odd_claude-${FAKE_WHEEL_VERSION}-py3-none-any.whl"\n'
PYPROJECT = '[project]\nname = "odd-claude"\nversion = "5.3.0"\n'


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tar(args: list[str]) -> str:
    r = subprocess.run(["tar", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


class PyRepo:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="odd-relpy-")
        os.makedirs(os.path.join(self.root, "scripts"))
        for n in ("release-payload", "bump-version"):
            src = entry(n)[1][0]
            shutil.copyfile(src, os.path.join(self.root, "scripts", os.path.basename(src)))
        self.put(f"{PAYLOAD_REL}/agents/odd-worker.md", "worker ${CLAUDE_PLUGIN_ROOT}\n")
        self.put(f"{PAYLOAD_REL}/support/a/b.md", "doc\n")
        self.put(f"{PAYLOAD_REL}/hooks/run.sh", "#!/bin/sh\n", 0o755)
        self.put(f"{PAYLOAD_REL}/not-shipped/x/index.txt", "never shipped\n")
        self.put("pyproject.toml", PYPROJECT)
        self.put("fakebin/uv", FAKE_UV, 0o755)

    def put(self, rel: str, body: str, mode: int = 0o644) -> None:
        p = Path(self.root, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
        p.chmod(mode)

    def done(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def run_py(r: PyRepo, name: str, args: list[str], env: dict[str, str] | None = None):
    command, base = entry(name)
    return subprocess.run(
        [command, os.path.join(r.root, "scripts", os.path.basename(base[0])), *args],
        cwd=r.root, capture_output=True, text=True,
        env={"PATH": f"{os.path.join(r.root, 'fakebin')}:/usr/bin:/bin", "HOME": r.root, "FAKE_WHEEL_VERSION": "5.3.0", **(env or {})},
    )


def py_version(r: PyRepo) -> str:
    return re.search(r'^version = "(.*)"$', Path(r.root, "pyproject.toml").read_text(), re.M).group(1)


def test_py_release_payload_writes_wheel_tarball_and_verifying_checksums():
    """py release-payload: writes the wheel, the versioned payload tarball (only PAYLOAD_ITEMS plus VERSION) and verifying checksums"""
    r = PyRepo()
    try:
        out = os.path.join(r.root, "out")
        res = run_py(r, "release-payload", ["--version", "5.3.0", "--bundle", out])
        assert res.returncode == 0, res.stderr
        tgz = os.path.join(out, "odd-claude-payload-5.3.0.tar.gz")
        names = sorted(n for n in tar(["-tzf", tgz]).split("\n") if n and not n.endswith("/"))
        assert names == ["odd-claude-5.3.0/VERSION", "odd-claude-5.3.0/agents/odd-worker.md", "odd-claude-5.3.0/hooks/run.sh", "odd-claude-5.3.0/support/a/b.md"]
        ex = tempfile.mkdtemp(prefix="odd-relpy-x-")
        try:
            tar(["-xzf", tgz, "-C", ex])
            assert Path(ex, "odd-claude-5.3.0/VERSION").read_text() == "5.3.0\n"
            assert Path(ex, "odd-claude-5.3.0/agents/odd-worker.md").read_text() == "worker ${CLAUDE_PLUGIN_ROOT}\n"
            assert os.stat(os.path.join(ex, "odd-claude-5.3.0/hooks/run.sh")).st_mode & 0o111 == 0o111
        finally:
            shutil.rmtree(ex, ignore_errors=True)
        lines = Path(out, "checksums.txt").read_text().strip().split("\n")
        assert [line.split("  ")[1] for line in lines] == ["odd-claude-payload-5.3.0.tar.gz", "odd_claude-5.3.0-py3-none-any.whl"]
        for line in lines:
            h, f = line.split("  ")
            assert h == sha(Path(out, f).read_bytes()), f
    finally:
        r.done()


def test_py_release_payload_deterministic_output():
    """py release-payload: deterministic output"""
    r = PyRepo()
    try:
        for d in ("a", "b"):
            assert run_py(r, "release-payload", ["--version", "5.3.0", "--bundle", os.path.join(r.root, d)]).returncode == 0
        for n in ("odd-claude-payload-5.3.0.tar.gz", "checksums.txt"):
            assert Path(r.root, "a", n).read_bytes() == Path(r.root, "b", n).read_bytes()
    finally:
        r.done()


def test_py_release_payload_bad_inputs_write_nothing():
    """py release-payload: a missing --bundle, a --bundle without a value, a missing or unsafe version and a failing build write nothing"""
    r = PyRepo()
    try:
        out = os.path.join(r.root, "out")
        cases = [
            (["--version", "5.3.0"], r"--bundle <path> is required", None),
            (["--version", "5.3.0", "--bundle"], r"--bundle <path> is required", None),
            (["--bundle", out], r"--version <v> is required", None),
            (["--version", "../x", "--bundle", out], r"invalid version", None),
            (["--version", "5.3.0", "--bundle", out], r"uv exploded", {"FAKE_UV_FAIL": "1"}),
            (["--version", "6.0.0", "--bundle", out], r"bump pyproject\.toml first", None),
        ]
        for args, msg, env in cases:
            res = run_py(r, "release-payload", args, env)
            assert res.returncode != 0, " ".join(args)
            assert re.search(msg, res.stderr), res.stderr
            assert not os.path.exists(out), " ".join(args)
    finally:
        r.done()


def test_py_bump_version_updates_pyproject_and_rejects_bad_input():
    """py bump-version: updates pyproject.toml preserving format; rejects bad semver and downgrades untouched; --allow-downgrade permits"""
    r = PyRepo()
    try:
        ok = run_py(r, "bump-version", ["5.4.0"])
        assert ok.returncode == 0, ok.stderr
        assert Path(r.root, "pyproject.toml").read_text() == PYPROJECT.replace("5.3.0", "5.4.0")
        for v in ["5.4", "v5.4.0", "01.2.3", "x"]:
            res = run_py(r, "bump-version", [v])
            assert res.returncode != 0, v
            assert re.search(r"invalid semver", res.stderr)
        assert re.search(r"downgrade", run_py(r, "bump-version", ["5.3.9"]).stderr)
        assert run_py(r, "bump-version", ["5.4.0-rc.1"]).returncode != 0, "a prerelease of the same version is lower"
        assert py_version(r) == "5.4.0"
        assert run_py(r, "bump-version", ["5.3.9", "--allow-downgrade"]).returncode == 0
        assert py_version(r) == "5.3.9"
    finally:
        r.done()
