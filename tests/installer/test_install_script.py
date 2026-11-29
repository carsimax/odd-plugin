"""scripts/install.sh run against fake gh and uv executables in a sandbox."""

import hashlib
import os
import signal
import stat
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "install.sh"
VERSION = "10.0.0"
WHEEL = f"odd_claude-{VERSION}-py3-none-any.whl"
PAYLOAD = f"odd-claude-payload-{VERSION}.tar.gz"

GH = """#!/bin/sh
echo "gh $*" >> "$FAKE_LOG"
case "$1 $2" in
  "auth status") [ -z "${FAKE_GH_UNAUTH:-}" ] ;;
  "release view") echo "v10.0.0" ;;
  "release download")
    dir=""; shift 2
    while [ $# -gt 0 ]; do [ "$1" = "--dir" ] && dir="$2"; shift; done
    cp "$FAKE_RELEASE"/* "$dir"/ ;;
  *) exit 2 ;;
esac
"""

UV = """#!/bin/sh
echo "uv $*" >> "$FAKE_LOG"
for a; do p="$a"; done
if [ "$1" = "venv" ]; then
  mkdir -p "$p/bin"
  printf '#!/bin/sh\\necho "odd-claude $*" >> "$FAKE_LOG"\\n' > "$p/bin/odd-claude"
  chmod 755 "$p/bin/odd-claude"
fi
if [ "$1 $2" = "pip install" ] && [ -n "${FAKE_UV_FAIL_PIP:-}" ]; then exit 3; fi
"""

STRICT_UV = UV.replace(
    'if [ "$1" = "venv" ]; then',
    'if [ "$1" = "venv" ]; then\n  case " $* " in *" --clear "*) ;; *) [ -e "$p" ] && { echo "A virtual environment already exists" >&2; exit 2; } ;; esac',
)


def _exe(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


@pytest.fixture
def sandbox(tmp_path):
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    _exe(bindir / "gh", GH)
    _exe(bindir / "uv", UV)
    release = tmp_path / "release"
    release.mkdir()
    (release / WHEEL).write_bytes(b"fake wheel")
    src = tmp_path / "payload-src"
    (src / "skills").mkdir(parents=True)
    (src / "skills" / "a.txt").write_text("skill")
    with tarfile.open(release / PAYLOAD, "w:gz") as tf:
        tf.add(src / "skills", arcname=f"odd-claude-{VERSION}/skills")
    _write_sums(release)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": f"{bindir}:/usr/bin:/bin",
        "HOME": str(home),
        "ODD_CLAUDE_HOME": str(home / ".odd-claude"),
        "FAKE_LOG": str(tmp_path / "log"),
        "FAKE_RELEASE": str(release),
        "TMPDIR": str(tmp_path),
    }
    return tmp_path, env, bindir, release, home


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _write_sums(release: Path) -> None:
    (release / "checksums.txt").write_text(
        f"{_sha(release / WHEEL)}  {WHEEL}\n{_sha(release / PAYLOAD)}  {PAYLOAD}\n"
    )


def _run(env, *args):
    return subprocess.run(
        ["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )


def test_installs_release(sandbox):
    tmp, env, _, _, home = sandbox
    r = _run(env)
    assert r.returncode == 0, r.stderr
    root = home / ".odd-claude"
    v = root / "versions" / VERSION
    assert (v / "skills" / "a.txt").read_text() == "skill"
    assert (v / "venv" / "bin" / "odd-claude").is_file()
    assert (root / "current").is_symlink()
    assert os.readlink(root / "current") == f"versions/{VERSION}"
    launcher = home / ".local" / "bin" / "odd-claude"
    assert f'exec "{root}/current/venv/bin/odd-claude" "$@"' in launcher.read_text()  # the v9 fallback is covered by its own test
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755
    log = (tmp / "log").read_text().splitlines()
    assert "gh auth status" in log
    assert any(l.startswith("gh release view --repo carsimax/odd-plugin") for l in log)
    assert any(
        l.startswith(f"gh release download v{VERSION} --repo carsimax/odd-plugin") and WHEEL in l and PAYLOAD in l and "checksums.txt" in l
        for l in log
    )
    assert f"uv venv --clear {v}/venv" in log
    assert any(l.startswith("uv pip install") and l.endswith(WHEEL) and f"{v}/venv/bin/python" in l for l in log)
    assert log[-1] == "odd-claude install --yes"
    assert not (home / ".claude").exists()


def test_repo_override_and_no_run(sandbox):
    tmp, env, *_ = sandbox
    env["ODD_CLAUDE_REPO"] = "me/fork"
    r = _run(env, "--no-run")
    assert r.returncode == 0, r.stderr
    log = (tmp / "log").read_text()
    assert "--repo me/fork" in log
    assert "odd-claude install" not in log


@pytest.mark.parametrize("asset", [WHEEL, PAYLOAD])
def test_checksum_mismatch_writes_nothing(sandbox, asset):
    tmp, env, _, release, home = sandbox
    (release / asset).write_bytes(b"tampered")
    r = _run(env)
    assert r.returncode == 1
    assert f"checksum mismatch for {asset}" in r.stderr
    assert not (home / ".odd-claude").exists()
    assert not (home / ".local").exists()
    assert "uv " not in (tmp / "log").read_text()


def test_missing_checksum_entry_aborts(sandbox):
    _, env, _, release, home = sandbox
    (release / "checksums.txt").write_text(f"{_sha(release / WHEEL)}  {WHEEL}\n")
    r = _run(env)
    assert r.returncode == 1
    assert f"checksums.txt has no entry for {PAYLOAD}" in r.stderr
    assert not (home / ".odd-claude").exists()


def test_missing_uv(sandbox):
    _, env, bindir, _, home = sandbox
    (bindir / "uv").unlink()
    r = _run(env)
    assert r.returncode == 1
    assert "uv is required" in r.stderr
    assert not (home / ".odd-claude").exists()


def test_unauthenticated_gh(sandbox):
    _, env, _, _, home = sandbox
    env["FAKE_GH_UNAUTH"] = "1"
    r = _run(env)
    assert r.returncode == 1
    assert "gh is not authenticated. Run: gh auth login" in r.stderr
    assert not (home / ".odd-claude").exists()


def test_rerun_same_version_succeeds(sandbox):
    _, env, bindir, _, home = sandbox
    _exe(bindir / "uv", STRICT_UV)
    assert _run(env, "--no-run").returncode == 0
    r = _run(env, "--no-run")
    assert r.returncode == 0, r.stderr
    assert (home / ".odd-claude" / "versions" / VERSION / "venv" / "bin" / "odd-claude").is_file()


def test_retry_after_failure_succeeds(sandbox):
    _, env, bindir, _, home = sandbox
    _exe(bindir / "uv", STRICT_UV)
    r = _run({**env, "FAKE_UV_FAIL_PIP": "1"}, "--no-run")
    assert r.returncode == 1
    root = home / ".odd-claude"
    assert not (root / "versions" / VERSION).exists()
    assert not (root / "current").exists()
    r = _run(env, "--no-run")
    assert r.returncode == 0, r.stderr
    assert (root / "current").is_symlink()


def test_payload_with_versioned_top_dir_lands_flat(sandbox):
    _, env, *_, home = sandbox
    assert _run(env, "--no-run").returncode == 0
    v = home / ".odd-claude" / "versions" / VERSION
    assert (v / "skills" / "a.txt").read_text() == "skill"
    assert not (v / f"odd-claude-{VERSION}").exists()


@pytest.mark.parametrize("names", [["skills/a.txt"], ["one/a.txt", "two/b.txt"]])
def test_payload_without_single_top_dir_aborts(sandbox, names):
    _, env, _, release, home = sandbox
    with tarfile.open(release / PAYLOAD, "w:gz") as tf:
        for n in names:
            (release / "f").write_text("x")
            tf.add(release / "f", arcname=n)
    _write_sums(release)
    r = _run(env)
    assert r.returncode == 1
    assert "exactly one top-level directory, odd-claude-" in r.stderr
    assert not (home / ".odd-claude").exists()


def _stage_old(home):
    v = home / ".odd-claude" / "versions" / VERSION
    (v / "venv" / "bin").mkdir(parents=True)
    (v / "hooks.json").write_text("staged")
    (v / "stale.txt").write_text("old")
    return v


def test_failure_keeps_a_version_dir_that_existed_before(sandbox):
    _, env, bindir, _, home = sandbox
    _exe(bindir / "uv", STRICT_UV)
    v = _stage_old(home)
    r = _run({**env, "FAKE_UV_FAIL_PIP": "1"}, "--no-run")
    assert r.returncode == 1
    assert (v / "hooks.json").read_text() == "staged"
    assert (v / "venv" / "bin").is_dir()
    assert [p.name for p in v.parent.iterdir()] == [VERSION]


def test_failure_keeps_broken_dir_current_points_at(sandbox):
    _, env, bindir, _, home = sandbox
    _exe(bindir / "uv", STRICT_UV)
    v = _stage_old(home)
    os.symlink(f"versions/{VERSION}", home / ".odd-claude" / "current")
    r = _run({**env, "FAKE_UV_FAIL_PIP": "1"}, "--no-run")
    assert r.returncode == 1
    assert (v / "hooks.json").read_text() == "staged"


def test_rebuild_over_existing_dir_replaces_it(sandbox):
    _, env, bindir, _, home = sandbox
    _exe(bindir / "uv", STRICT_UV)
    v = _stage_old(home)
    r = _run(env, "--no-run")
    assert r.returncode == 0, r.stderr
    assert not (v / "stale.txt").exists()
    assert (v / "skills" / "a.txt").is_file()
    assert [p.name for p in v.parent.iterdir()] == [VERSION]


def test_no_bin_dir_after_build_failure(sandbox):
    _, env, _, _, home = sandbox
    r = _run({**env, "FAKE_UV_FAIL_PIP": "1"}, "--no-run")
    assert r.returncode == 1
    assert not (home / ".local").exists()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_during_build_restores_the_previous_dir(sandbox, sig):
    tmp, env, bindir, _, home = sandbox
    assert Path(env["HOME"]).is_relative_to(tmp)
    _exe(bindir / "uv", UV.replace('if [ "$1" = "venv" ]', 'if [ "$1" = "pip" ]; then touch "$FAKE_LOG.building"; exec sleep 30; fi\nif [ "$1" = "venv" ]'))
    v = home / ".odd-claude" / "versions" / VERSION
    (v / "venv" / "bin").mkdir(parents=True)
    (v / "hooks.json").write_text("staged")
    p = subprocess.Popen(
        ["sh", str(SCRIPT), "--no-run"], env=env, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    marker = Path(env["FAKE_LOG"] + ".building")
    deadline = time.monotonic() + 20
    while not marker.exists():  # sync point: the fake build is running and blocked
        assert time.monotonic() < deadline and p.poll() is None, "the build never started"
        time.sleep(0.02)
    os.killpg(p.pid, sig)
    p.communicate(timeout=10)
    assert p.returncode != 0
    assert (v / "hooks.json").read_text() == "staged"
    assert not list(v.parent.glob(f".{VERSION}.old-*"))


def test_the_launcher_falls_back_to_the_v9_bundle_after_a_rollback_to_v9(sandbox):
    tmp, env, bindir, _release, home = sandbox
    assert _run(env, "--no-run").returncode == 0
    odd = home / ".odd-claude"
    launcher = home / ".local" / "bin" / "odd-claude"
    # v10 active: the venv entry runs.
    assert subprocess.run([str(launcher), "x"], env=env, capture_output=True, text=True).returncode == 0
    assert "odd-claude x" in Path(env["FAKE_LOG"]).read_text()
    # Roll back to a v9 version dir (no venv); the v9 bundle in bin/ is kept by a rollback.
    (odd / "versions" / "9.2.0").mkdir()
    (odd / "current").unlink()
    (odd / "current").symlink_to("versions/9.2.0")
    _exe(bindir / "node", '#!/bin/sh\necho "node $*" >> "$FAKE_LOG"\n')
    (odd / "bin").mkdir(exist_ok=True)
    (odd / "bin" / "odd-claude.mjs").write_text("// v9 bundle")
    r = subprocess.run([str(launcher), "status"], env=env, capture_output=True, text=True)
    assert r.returncode == 0
    assert f"node {odd}/bin/odd-claude.mjs status" in Path(env["FAKE_LOG"]).read_text()
    # Without the v9 bundle (purged): a clear message, never a silent 126.
    (odd / "bin" / "odd-claude.mjs").unlink()
    r = subprocess.run([str(launcher), "status"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "scripts/install.sh" in r.stderr


def test_install_script_is_executable():
    assert os.access(SCRIPT, os.X_OK)
    root = SCRIPT.parents[1]
    out = subprocess.run(["git", "ls-files", "-s", "scripts/install.sh"], cwd=root, capture_output=True, text=True, check=True).stdout
    assert out.startswith("100755 ")


def test_a_v9_only_latest_release_fails_clearly_and_writes_nothing(tmp_path):
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "odd-claude.mjs").write_text("x\n")
    (rel / "checksums.txt").write_text(hashlib.sha256(b"x\n").hexdigest() + "  odd-claude.mjs\n")
    b = tmp_path / "bin"
    b.mkdir()
    _exe(
        b / "gh",
        '#!/bin/sh\ncase "$1 $2" in "auth status") exit 0;; "release view") echo v9.2.0; exit 0;;\n'
        ' "release download") shift 2; while [ $# -gt 0 ]; do case "$1" in --dir) d=$2; shift 2;;'
        ' --pattern) [ -f "$REL/$2" ] && cp "$REL/$2" "$d/"; shift 2;; *) shift;; esac; done; exit 0;; esac; exit 1\n',
    )
    _exe(b / "uv", '#!/bin/sh\necho called >> "$UVLOG"\n')
    env = {
        "PATH": f"{b}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "REL": str(rel),
        "UVLOG": str(tmp_path / "uv.log"), "ODD_CLAUDE_HOME": str(tmp_path / "odd"), "ODD_CLAUDE_BIN_DIR": str(tmp_path / "lb"),
    }
    r = subprocess.run(["sh", str(SCRIPT), "--no-run"], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "release v9.2.0 has no odd_claude-9.2.0-py3-none-any.whl" in r.stderr
    assert not (tmp_path / "odd").exists() and not (tmp_path / "lb").exists() and not (tmp_path / "uv.log").exists()


def test_a_v9_only_release_says_it_is_not_v10_and_how_to_install_v9(tmp_path):
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "odd-claude.mjs").write_text("x\n")
    b = tmp_path / "bin"
    b.mkdir()
    _exe(
        b / "gh",
        '#!/bin/sh\ncase "$1 $2" in "auth status") exit 0;; "release view") echo v9.2.0; exit 0;; "release download") exit 0;; esac; exit 1\n',
    )
    _exe(b / "uv", "#!/bin/sh\nexit 0\n")
    env = {"PATH": f"{b}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "ODD_CLAUDE_HOME": str(tmp_path / "odd"), "ODD_CLAUDE_BIN_DIR": str(tmp_path / "lb")}
    r = subprocess.run(["sh", str(SCRIPT), "--no-run"], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "release v9.2.0 has no odd_claude-9.2.0-py3-none-any.whl: it is not a v10 release." in r.stderr
    assert "gh api 'repos/carsimax/odd-plugin/contents/scripts/install.sh?ref=v9.2.0' -H 'Accept: application/vnd.github.raw' | sh -s -- --version 9.2.0" in r.stderr


def test_the_v9_route_pins_9_2_0():
    root = SCRIPT.parents[1]
    route = "contents/scripts/install.sh?ref=v9.2.0' -H 'Accept: application/vnd.github.raw' | sh -s -- --version 9.2.0"
    assert route in SCRIPT.read_text()
    for doc in ("README.md", "docs/manual.md"):
        assert route.replace("'Accept: application/vnd.github.raw'", '"Accept: application/vnd.github.raw"') in (root / doc).read_text(), doc
