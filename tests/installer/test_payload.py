"""Payload staging beyond the v9 specs: modes, the uv venv + wheel step (fake runner, one real uv run), release asset names."""
import os
import shutil
import subprocess

import pytest

from installer.kit import make_home, make_source, make_wheel, put
from odd_claude.installer.payload import VenvSpec, active_version, venv_ready, assert_version, compare_versions, list_versions, stage_payload
from odd_claude.installer.release import CHECKSUMS_ASSET, RELEASE_REPO, payload_asset, payload_top_dir, release_repo, release_tag, wheel_asset


def fake_run(calls):
    """Records each uv call and plays its effect: `uv build` writes a wheel, `uv venv` makes venv/bin/python."""

    def run(cmd):
        calls.append(list(cmd))
        if cmd[1] == "build":
            out = cmd[cmd.index("--out-dir") + 1]
            open(os.path.join(out, "odd_claude-1.0.0-py3-none-any.whl"), "wb").write(b"built")
        elif cmd[1] == "venv":
            os.makedirs(os.path.join(cmd[-1], "bin"))
            open(os.path.join(cmd[-1], "bin", "python"), "wb").close()

    return run


def test_compare_versions_orders_numeric_core_and_ranks_a_prerelease_below_its_release():
    assert [compare_versions(a, b) for a, b in [("1.0.0", "1.0.0"), ("1.2.0", "1.10.0"), ("v2.0.0", "1.9.9"), ("1.0.0-rc.1", "1.0.0"), ("1.0.0-rc.2", "1.0.0-rc.10"), ("1.0.0-alpha", "1.0.0-1")]] == [0, -1, 1, -1, -1, 1]


def test_assert_version_accepts_plain_segments_only():
    assert_version("10.0.0-rc.1+build.5")
    for bad in ["", "../x", "a/b", ".hidden", "1..2"]:
        with pytest.raises(ValueError, match="invalid version"):
            assert_version(bad)


def test_stage_payload_keeps_file_modes(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    put(src, "statusline/statusline.sh", "#!/bin/sh\n", 0o755)
    stage_payload(src, paths, "1.0.0")
    assert os.stat(os.path.join(paths.current_link, "statusline/statusline.sh")).st_mode & 0o777 == 0o755


def test_stage_payload_without_a_venv_spec_builds_no_venv_and_does_not_call_uv(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.0.0")
    assert not os.path.exists(os.path.join(paths.current_link, "venv"))


def test_venv_is_built_from_the_source_wheel_with_uv_and_current_points_at_the_version(tmp_path):
    src, paths, calls = make_source(tmp_path), make_home(tmp_path).paths, []
    r = stage_payload(src, paths, "1.0.0", VenvSpec(wheel_source="/repo", run=fake_run(calls), python="3.14"))
    vdir = os.path.join(paths.versions_dir, "1.0.0")
    assert r.venv_built is True
    assert [c[:3] for c in calls] == [["uv", "build", "--wheel"], ["uv", "venv", "--python"], ["uv", "pip", "install"]]
    assert calls[0][-1] == "/repo"
    assert calls[1] == ["uv", "venv", "--python", "3.14", os.path.join(vdir, "venv")]
    assert calls[2][:5] == ["uv", "pip", "install", "--python", os.path.join(vdir, "venv", "bin", "python")]
    assert calls[2][-1].endswith("odd_claude-1.0.0-py3-none-any.whl")
    assert os.readlink(paths.current_link) == os.path.join("versions", "1.0.0")
    assert os.path.exists(os.path.join(paths.current_link, "venv", "bin", "python"))


def test_a_prebuilt_wheel_skips_the_build_and_an_up_to_date_venv_is_not_rebuilt(tmp_path):
    src, paths, calls = make_source(tmp_path), make_home(tmp_path).paths, []
    spec = VenvSpec(wheel=make_wheel(tmp_path), run=fake_run(calls))
    stage_payload(src, paths, "1.0.0", spec)
    assert [c[1] for c in calls] == ["venv", "pip"]
    r = stage_payload(src, paths, "1.0.0", spec)
    assert (r.changed, r.venv_built, len(calls)) == (False, False, 2), "venv, wheel and payload unchanged: idempotent"
    put(src, "support/memory.md", "changed\n")
    r = stage_payload(src, paths, "1.0.0", spec)
    assert (r.changed, r.venv_built, len(calls)) == (True, False, 2), "same wheel: the venv is carried across the payload swap"
    assert venv_ready(r.version_dir)


def test_changed_wheel_same_payload_rebuilds_venv(tmp_path):
    src, paths, calls = make_source(tmp_path), make_home(tmp_path).paths, []
    stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path, b"wheel-1"), run=fake_run(calls)))
    r = stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path, b"wheel-2"), run=fake_run(calls)))
    assert (r.changed, r.venv_built) == (True, True)
    assert [c[1] for c in calls] == ["venv", "pip", "venv", "pip"]
    assert venv_ready(r.version_dir) and active_version(paths) == "1.0.0"


def test_restage_active_version_keeps_working_venv_on_failure(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path, b"wheel-1"), run=fake_run([])))
    put(src, "support/memory.md", "new payload\n")

    def boom(cmd):
        if cmd[1] == "pip":
            raise RuntimeError("uv pip failed")
        fake_run([])(cmd)

    with pytest.raises(RuntimeError, match="uv pip failed"):
        stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path, b"wheel-2"), run=boom))
    assert active_version(paths) == "1.0.0"
    assert venv_ready(os.path.join(paths.versions_dir, "1.0.0")), "the previous venv is back"
    assert open(os.path.join(paths.versions_dir, "1.0.0/support/memory.md")).read() == "memory doc\n", "the previous payload is intact"
    assert sorted(os.listdir(paths.versions_dir)) == ["1.0.0"], "no temp leftovers"
    r = stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path, b"wheel-2"), run=fake_run([])))
    assert (r.changed, r.venv_built) == (True, True), "a retry still sees the old wheel stamp and rebuilds"


def test_restage_without_spec_does_not_drop_venv(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path), run=fake_run([])))
    put(src, "support/memory.md", "new payload\n")
    r = stage_payload(src, paths, "1.0.0")
    assert r.changed is True
    assert venv_ready(os.path.join(paths.current_link)), "current still has its venv"
    assert open(os.path.join(paths.current_link, "support/memory.md")).read() == "new payload\n"


def test_a_failing_uv_leaves_no_venv_and_does_not_switch_current(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths

    def boom(cmd):
        if cmd[1] == "pip":
            raise RuntimeError("uv pip failed")
        fake_run([])(cmd)

    with pytest.raises(RuntimeError, match="uv pip failed"):
        stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path), run=boom))
    assert active_version(paths) is None
    assert not os.path.exists(os.path.join(paths.versions_dir, "1.0.0", "venv"))
    stage_payload(src, paths, "1.0.0", VenvSpec(wheel=make_wheel(tmp_path), run=fake_run([])))
    assert active_version(paths) == "1.0.0", "a retry finds the venv missing and builds it"
    assert list_versions(paths) == ["1.0.0"]


def test_release_contract_names():
    assert (RELEASE_REPO, CHECKSUMS_ASSET) == ("carsimax/odd-plugin", "checksums.txt")
    assert release_repo({}) == "carsimax/odd-plugin" and release_repo({"ODD_CLAUDE_REPO": "me/fork"}) == "me/fork" and release_repo({"ODD_CLAUDE_REPO": ""}) == RELEASE_REPO
    assert (release_tag("10.0.0"), wheel_asset("10.0.0"), payload_asset("10.0.0"), payload_top_dir("10.0.0")) == ("v10.0.0", "odd_claude-10.0.0-py3-none-any.whl", "odd-claude-payload-10.0.0.tar.gz", "odd-claude-10.0.0")


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv not installed")
def test_real_uv_builds_a_wheel_creates_the_venv_and_installs_it(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("UV_OFFLINE", "1")
    proj = tmp_path / "proj"
    (proj / "src" / "demo_pkg").mkdir(parents=True)
    (proj / "src" / "demo_pkg" / "__init__.py").write_text("VALUE = 42\n")
    (proj / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "1.2.3"\nrequires-python = ">=3.10"\n\n[build-system]\nrequires = ["uv_build>=0.13,<0.14"]\nbuild-backend = "uv_build"\n')
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.2.3", VenvSpec(wheel_source=str(proj)))
    py = os.path.join(paths.current_link, "venv", "bin", "python")
    out = subprocess.run([py, "-c", "import demo_pkg; print(demo_pkg.VALUE)"], capture_output=True, text=True)
    assert (out.returncode, out.stdout.strip()) == (0, "42"), out.stderr
