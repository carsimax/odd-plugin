import hashlib, json, os, re, subprocess
import pytest
from installer.kit import make_home, make_source, make_wheel, put, read
from installer.update_kit import fail, gh_runner, make_release, fake_uv
from odd_claude.installer import update as U
from odd_claude.installer.models import default_selection
from odd_claude.installer.payload import VenvSpec, active_version, list_versions, venv_ready
from odd_claude.installer.plan import InstallOptions, run_install
from odd_claude.installer.update import rollback, run_update

sel = default_selection()

def installed(tmp_path, v="1.0.0"):
    h = make_home(tmp_path)
    run_install(InstallOptions(h.paths, make_source(tmp_path), v, sel, VenvSpec(wheel=make_wheel(tmp_path, f"w{v}".encode()), run=fake_uv())))
    put(os.path.join(h.paths.versions_dir, v, "venv"), "marker", "old venv\n")
    return h

def tree(d):
    out = {}
    for root, dirs, files in os.walk(d):
        for n in files + [x for x in dirs if os.path.islink(os.path.join(root, x))]:
            p = os.path.join(root, n)
            st = os.lstat(p)
            out[os.path.relpath(p, d)] = (oct(st.st_mode), os.readlink(p) if os.path.islink(p) else hashlib.sha256(open(p, "rb").read()).hexdigest())
    return out

def snap(h):
    return (os.readlink(h.paths.current_link), tree(os.path.join(h.paths.versions_dir, "1.0.0")), tree(h.paths.claude_dir),
            sorted(os.listdir(h.paths.versions_dir)), sorted(n for n in os.listdir(h.paths.odd_home) if n != "settings-state.json"))

def err_on(cmd, arg0, msg="boom"):
    return lambda c: fail(msg) if c["cmd"] == cmd and c["args"][0] == arg0 else None

CASES = {
    "gh-download": (dict(), lambda c: fail("dl boom") if c["cmd"] == "gh" and c["args"][1] == "download" else None, "download of v2.0.0 failed: dl boom", None),
    "missing-wheel-sum": (dict(omit_checksum_for="odd_claude-2.0.0-py3-none-any.whl"), None, "no checksum entry for odd_claude-2.0.0-py3-none-any.whl in checksums.txt", None),
    "missing-payload-sum": (dict(omit_checksum_for="odd-claude-payload-2.0.0.tar.gz"), None, "no checksum entry for odd-claude-payload-2.0.0.tar.gz in checksums.txt", None),
    "tamper-wheel": (dict(tamper="wheel"), None, "checksum mismatch for odd_claude-2.0.0-py3-none-any.whl", None),
    "tamper-payload": (dict(tamper="payload"), None, "checksum mismatch for odd-claude-payload-2.0.0.tar.gz", None),
    "tar-list": (dict(), err_on("tar", "-tzf"), None, None),
    "tar-extract": (dict(), err_on("tar", "-xzf"), "extraction failed: boom", None),
    "uv-venv": (dict(), err_on("uv", "venv"), None, True),
    "uv-pip": (dict(), err_on("uv", "pip"), None, True),
}

@pytest.mark.parametrize("case", list(CASES))
def test_failure_leaves_previous_intact(tmp_path, case):
    rel_kw, extra, msg, rb = CASES[case]
    h = installed(tmp_path)
    before = snap(h)
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0", **rel_kw), extra)[0], {}, h.paths, sel)
    assert r.status == "failed", r
    if msg: assert r.error == msg
    assert r.rolled_back is rb
    assert snap(h) == before
    assert read(os.path.join(h.paths.current_link, "venv", "marker")) == "old venv\n"

def test_post_stage_file_failure(tmp_path, monkeypatch):
    h = installed(tmp_path)
    before = snap(h)
    real = U.apply_install_files
    n = []
    def boom(p, plan):
        if not n:
            n.append(1); raise OSError("disk full")
        return real(p, plan)
    import odd_claude.installer.plan as P
    monkeypatch.setattr(P, "apply_install_files", boom)
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, sel)
    assert (r.status, r.error, r.rolled_back) == ("failed", "disk full", True)
    assert snap(h) == before

def test_no_previous_version_venv_failure_leftover(tmp_path):
    h = make_home(tmp_path)
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"), err_on("uv", "pip"))[0], {}, h.paths, sel)
    assert (r.status, r.rolled_back) == ("failed", False)
    assert not os.path.lexists(h.paths.current_link)

def test_force_same_version_uv_failure_keeps_old_venv(tmp_path):
    h = installed(tmp_path, "2.0.0")
    cur = os.readlink(h.paths.current_link)
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"), err_on("uv", "pip"))[0], {}, h.paths, sel, force=True)
    assert r.status == "failed" and r.rolled_back is True
    assert os.readlink(h.paths.current_link) == cur
    assert read(os.path.join(h.paths.versions_dir, "2.0.0", "venv", "marker")) == "old venv\n"
    assert [n for n in os.listdir(h.paths.versions_dir)] == ["2.0.0"]

def test_rollback_symlinked_version_dir(tmp_path):
    h = installed(tmp_path)
    real = os.path.join(h.paths.versions_dir, "1.0.0")
    os.rename(real, os.path.join(h.paths.odd_home, "elsewhere"))
    os.symlink(os.path.join(h.paths.odd_home, "elsewhere"), real)
    r = rollback(h.paths, sel)
    assert (r.ok, r.error) == (False, "no previous version is installed")

def test_rollback_missing_dir_target(tmp_path):
    h = installed(tmp_path)
    r = rollback(h.paths, sel, to="0.9.0")
    assert (r.ok, r.from_, r.to, r.error) == (False, "1.0.0", None, "version 0.9.0 is not installed (installed: 1.0.0)")

def test_rollback_no_current(tmp_path):
    h = installed(tmp_path)
    os.unlink(h.paths.current_link)
    assert rollback(h.paths, sel).error == "no previous version is installed"
    r = rollback(h.paths, sel, to="1.0.0")
    assert r.ok is True and active_version(h.paths) == "1.0.0"
