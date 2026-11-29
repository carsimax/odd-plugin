"""scripts/release_payload.py through its CLI: asset names, tarball shape, determinism, rejections that write nothing, and the assets installing through the update path."""
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from installer.kit import make_home
from installer.update_kit import FixtureRelease, gh_runner
from odd_claude.installer.models import default_selection
from odd_claude.installer.payload import PAYLOAD_ITEMS
from odd_claude.installer.release import CHECKSUMS_ASSET, payload_asset, payload_top_dir, wheel_asset
from odd_claude.installer.update import run_update
from odd_claude.lib.version import plugin_version
from release.kit import REPO, fake_uv_bin, make_layout, run_script

V = "5.3.0"


@pytest.fixture
def lay(tmp_path):
    return make_layout(tmp_path), fake_uv_bin(tmp_path), tmp_path


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(root, fakebin, out, version=V, **env):
    return run_script(root, "release_payload.py", ["--version", version, "--bundle", str(out)], fakebin, FAKE_WHEEL_VERSION=version, **env)


def test_writes_the_three_assets_with_verifying_checksums(lay):
    root, fb, base = lay
    out = base / "out"
    r = build(root, fb, out)
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(out)) == sorted([payload_asset(V), wheel_asset(V), CHECKSUMS_ASSET])
    lines = (out / CHECKSUMS_ASSET).read_text().splitlines()
    assert [ln.split("  ")[1] for ln in lines] == [payload_asset(V), wheel_asset(V)]
    for ln in lines:
        h, f = ln.split("  ")
        assert h == sha(out / f)
    assert r.stdout.splitlines() == [str(out / payload_asset(V)), str(out / wheel_asset(V)), str(out / CHECKSUMS_ASSET)]
    assert r.stderr == ""


def test_tarball_has_one_versioned_top_dir_with_only_payload_items_and_a_version_file(lay):
    root, fb, base = lay
    out = base / "out"
    build(root, fb, out)
    top = payload_top_dir(V)
    with tarfile.open(out / payload_asset(V)) as tf:
        members = {m.name: m for m in tf.getmembers()}
        for n, m in members.items():
            assert n == top or n.startswith(top + "/"), n
            assert n == top or n.split("/")[1] in (*PAYLOAD_ITEMS, "VERSION"), n
        assert {n for n, m in members.items() if m.isfile()} == {f"{top}/{p}" for p in ("agents/odd-worker.md", "support/a/b.md", "hooks/run.sh", "VERSION")}
        assert tf.extractfile(members[f"{top}/VERSION"]).read() == f"{V}\n".encode()
        assert tf.extractfile(members[f"{top}/agents/odd-worker.md"]).read() == b"worker ${CLAUDE_PLUGIN_ROOT}\n"  # raw: staging resolves placeholders
        assert members[f"{top}/hooks/run.sh"].mode == 0o755 and members[f"{top}/support/a/b.md"].mode == 0o644
        assert all(m.mode == 0o755 for m in members.values() if m.isdir())
        assert all(m.uid == 0 and m.gid == 0 and m.mtime == 0 for m in members.values())


def test_output_is_deterministic(lay):
    root, fb, base = lay
    build(root, fb, base / "a")
    build(root, fb, base / "b")
    for n in (payload_asset(V), CHECKSUMS_ASSET):
        assert (base / "a" / n).read_bytes() == (base / "b" / n).read_bytes()


@pytest.mark.parametrize("args", [["--version", V], ["--version", V, "--bundle"]])
def test_bundle_is_required_and_needs_a_value_writing_nothing(lay, args):
    root, fb, base = lay
    r = run_script(root, "release_payload.py", args, fb, FAKE_WHEEL_VERSION=V)
    assert r.returncode == 1 and r.stdout == ""
    assert r.stderr == "release-payload: --bundle <path> is required\n"
    assert sorted(os.listdir(base)) == ["fakebin", "repo"]


def test_bundle_followed_by_another_flag_is_rejected_writing_nothing(lay):
    root, fb, base = lay
    r = run_script(root, "release_payload.py", ["--bundle", "--version", V], fb, FAKE_WHEEL_VERSION=V)
    assert r.returncode == 1 and r.stdout == ""
    assert r.stderr == "release-payload: --bundle <path> is required\n"
    assert sorted(os.listdir(base)) == ["fakebin", "repo"] and not (base / "repo" / "--version").exists()


def test_missing_or_invalid_version_is_rejected_writing_nothing(lay):
    root, fb, base = lay
    out = base / "out"
    none = run_script(root, "release_payload.py", ["--bundle", str(out)], fb)
    assert none.returncode == 1 and none.stderr == "release-payload: --version <v> is required\n"
    bad = run_script(root, "release_payload.py", ["--version", "../x", "--bundle", str(out)], fb)
    assert bad.returncode == 1 and bad.stderr == 'release-payload: invalid version "../x"\n'
    assert not out.exists()


def test_a_failing_wheel_build_stops_the_release_writing_nothing(lay):
    root, fb, base = lay
    out = base / "out"
    r = build(root, fb, out, FAKE_UV_FAIL="1")
    assert r.returncode == 1 and r.stdout == ""
    assert "uv exploded" in r.stderr and r.stderr.startswith("release-payload: ")
    assert not out.exists()


def test_a_wheel_for_another_version_is_rejected_writing_nothing(lay):
    root, fb, base = lay
    out = base / "out"
    r = run_script(root, "release_payload.py", ["--version", "6.0.0", "--bundle", str(out)], fb, FAKE_WHEEL_VERSION=V)
    assert r.returncode == 1
    assert r.stderr == f"release-payload: the wheel is odd_claude-{V}-py3-none-any.whl but --version 6.0.0 needs {wheel_asset('6.0.0')}; bump pyproject.toml first\n"
    assert not out.exists()


@pytest.mark.skipif(shutil.which("uv") is None or shutil.which("jq") is None, reason="needs uv and jq")
def test_the_real_assets_install_through_the_update_path_and_the_status_line_shows_the_version(tmp_path):
    """Real `uv build`, real tar; only gh and `uv venv` are the fakes of the update kit (no network, no real ~/.claude)."""
    v = plugin_version()
    out = tmp_path / "bundle"
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "release_payload.py"), "--version", v, "--bundle", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rel = FixtureRelease(v, str(out), payload_asset(v), wheel_asset(v), CHECKSUMS_ASSET)
    h = make_home(tmp_path)
    runner, _ = gh_runner(rel)
    res = run_update(runner, {}, h.paths, default_selection(), force=True)
    assert res.status == "updated" and res.error is None, res
    vdir = Path(h.paths.versions_dir) / v
    assert (vdir / "VERSION").read_text() == f"{v}\n"
    assert not (vdir / "package.json").exists() and (vdir / "statusline" / "statusline.sh").exists()
    sl = subprocess.run(["/bin/bash", str(Path(h.paths.current_link) / "statusline" / "statusline.sh")], input='{"model":{"display_name":"M"}}', capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": h.home})
    assert sl.returncode == 0 and f"odd v{v}" in sl.stdout


def test_real_payload_tarball_lists_exactly_the_files_of_base_570a47a_with_only_the_source_prefix_changed(tmp_path):
    """The fixture is `git ls-tree -r --name-only 570a47a` of the nine PAYLOAD_ITEMS dirs under their old source dir, with that source prefix removed."""
    expected = (Path(__file__).parent / "fixtures" / "base-570a47a-payload-files.txt").read_text().split()
    out, v = tmp_path / "out", plugin_version()
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "release_payload.py"), "--version", v, "--bundle", str(out)], capture_output=True, text=True,
                       env={"PATH": f"{fake_uv_bin(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_WHEEL_VERSION": v, "PYTHONPATH": str(REPO / "src")})
    assert r.returncode == 0, r.stderr
    top = payload_top_dir(v)
    with tarfile.open(out / payload_asset(v)) as tf:
        files = sorted(m.name[len(top) + 1:] for m in tf.getmembers() if m.isfile())
    assert [f for f in files if f != "VERSION"] == sorted(expected)
