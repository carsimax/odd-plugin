"""Guards of setup_fs that only the retired v9 differential (test_diff_setup_fs) exercised: the deny-profile write path refuses a dangling
symlink and a read-only settings file exactly like apply_mode, and a failing backups mkdir keeps node's errno and the leaf path."""
import hashlib
import os
from pathlib import Path

import pytest
from odd_claude.lib.setup_fs import SetupOptions, apply_deny_profile, apply_mode, list_backups, plan_deny

IS_ROOT = hasattr(os, "getuid") and os.getuid() == 0
SAMPLE = '{\n  "permissions": { "defaultMode": "default" }\n}\n'


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def test_deny_profile_on_a_dangling_symlink_is_an_error_and_the_link_is_kept(tmp_path):
    settings, data = str(tmp_path / "settings.json"), str(tmp_path / "data")
    os.symlink(tmp_path / "dotfiles" / "settings.json", settings)
    assert plan_deny(SetupOptions(settings, data), "install").error == f"{settings} is a dangling symlink"
    r = apply_deny_profile(SetupOptions(settings, data), "install")
    assert (r.status, r.error) == ("error", f"{settings} is a dangling symlink")
    assert os.path.islink(settings) and not (tmp_path / "dotfiles").exists() and list_backups(data) == [] and not os.path.exists(data)


@pytest.mark.skipif(IS_ROOT, reason="root can write read-only files")
def test_deny_profile_refuses_a_read_only_settings_file_and_writes_nothing(tmp_path):
    settings, data = tmp_path / "settings.json", str(tmp_path / "data")
    settings.write_text(SAMPLE)
    os.chmod(settings, 0o444)
    before = sha(settings)
    try:
        r = apply_deny_profile(SetupOptions(str(settings), data), "install")
        assert (r.status, r.error) == ("error", f"{settings} is not writable by this user (read-only?); refusing to overwrite it")
        assert sha(settings) == before and list_backups(data) == [] and not os.path.exists(data)
    finally:
        os.chmod(settings, 0o600)


@pytest.mark.parametrize("kind, code", [("dangling", "ENOENT"), ("file-ancestor", "ENOTDIR")] + ([] if IS_ROOT else [("read-only", "EACCES")]))
def test_a_failing_backups_mkdir_keeps_the_errno_and_the_leaf_path_and_settings_are_untouched(tmp_path, kind, code):
    settings, data = tmp_path / "settings.json", tmp_path / "data"
    settings.write_text(SAMPLE)
    if kind == "dangling":
        data.mkdir()
        os.symlink(tmp_path / "nowhere", data / "backups")
    elif kind == "file-ancestor":
        data.write_text("a file, not a dir")
    else:
        data.mkdir()
        os.chmod(data, 0o500)
    before = sha(settings)
    try:
        r = apply_mode(SetupOptions(str(settings), str(data)), "plan")
    finally:
        if kind == "read-only":
            os.chmod(data, 0o700)
    assert r.status == "error" and r.error.startswith(f"write failed: {code}: ") and r.error.endswith(f", mkdir '{data}/backups'; settings left as they were")
    assert sha(settings) == before


def test_a_symlink_loop_is_an_inspect_error_naming_the_stat_call_and_settings_are_untouched(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    os.symlink(b, a)
    os.symlink(a, b)
    data = str(tmp_path / "data")
    r = apply_mode(SetupOptions(str(a), data), "plan")
    assert r.status == "error"
    assert r.error.startswith(f"cannot inspect {a}: ELOOP: too many symbolic links encountered, stat '") and r.error.endswith("a'")
    assert os.path.islink(a) and os.path.islink(b) and not os.path.exists(data)
