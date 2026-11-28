"""Port of v9 lib/setup-safety.spec.ts (file modes, read-only files, symlinks) plus the SKILL.md injection check."""
import hashlib
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

import pytest
from odd_claude.lib.setup_fs import SetupOptions, apply_mode, apply_restore, list_backups

SAMPLE = '{\n  "env": { "K": "secret" },\n  "permissions": { "defaultMode": "default" }\n}\n'
ROOT = Path(__file__).resolve().parents[2]
IS_ROOT = hasattr(os, "getuid") and os.getuid() == 0


def at(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def perm(p):
    return stat.S_IMODE(os.stat(p).st_mode)


@pytest.fixture
def s(tmp_path):
    settings, data = str(tmp_path / "settings.json"), str(tmp_path / "data")
    return tmp_path, settings, data


def test_apply_preserves_the_original_file_mode_0600_and_creates_0600_backups(s):
    _, settings, data = s
    Path(settings).write_text(SAMPLE)
    os.chmod(settings, 0o600)
    r = apply_mode(SetupOptions(settings, data), "plan")
    assert r.status == "applied" and perm(settings) == 0o600 and perm(r.backup_path) == 0o600


def test_restore_preserves_the_file_mode_and_writes_0600_backups(s):
    _, settings, data = s
    Path(settings).write_text(SAMPLE)
    os.chmod(settings, 0o640)
    apply_mode(SetupOptions(settings, data, at("2026-11-18T17:00:00.000Z")), "plan")
    r = apply_restore(SetupOptions(settings, data, at("2026-11-18T17:00:01.000Z")))
    assert r.status == "applied" and perm(settings) == 0o640
    for b in list_backups(data):
        assert perm(os.path.join(data, "backups", b)) == 0o600


@pytest.mark.skipif(IS_ROOT, reason="root can write read-only files")
def test_apply_and_restore_refuse_a_read_only_settings_file_error_nothing_written_no_backup(s):
    _, settings, data = s
    Path(settings).write_text(SAMPLE)
    os.chmod(settings, 0o400)
    before = sha(settings)
    try:
        r = apply_mode(SetupOptions(settings, data), "plan")
        assert r.status == "error" and "not writable" in r.error
        assert r.error == f"{settings} is not writable by this user (read-only?); refusing to overwrite it"
        assert sha(settings) == before and perm(settings) == 0o400 and list_backups(data) == []
        assert apply_restore(SetupOptions(settings, data)).status == "error"
    finally:
        os.chmod(settings, 0o600)


def test_a_symlinked_settings_json_stays_a_symlink_and_its_target_is_updated_restore_too(s):
    tmp, settings, data = s
    real = tmp / "dotfiles" / "settings.real.json"
    real.parent.mkdir()
    real.write_text(SAMPLE)
    os.symlink(real, settings)
    original = sha(real)
    r = apply_mode(SetupOptions(settings, data, at("2026-11-18T17:00:00.000Z")), "plan")
    assert r.status == "applied" and os.path.islink(settings)
    assert '"defaultMode": "plan"' in real.read_text()
    assert Path(r.backup_path).read_text() == SAMPLE
    assert [f for f in os.listdir(real.parent) if f.endswith(".tmp")] == []
    rr = apply_restore(SetupOptions(settings, data, at("2026-11-18T17:00:01.000Z")))
    assert rr.status == "applied" and os.path.islink(settings) and sha(real) == original


def test_a_dangling_symlink_is_an_error_and_nothing_is_written(s):
    tmp, settings, data = s
    os.symlink(tmp / "nowhere.json", settings)
    r = apply_mode(SetupOptions(settings, data), "plan")
    assert r.status == "error" and r.error == f"{settings} is a dangling symlink"
    assert os.path.islink(settings) and list_backups(data) == [] and not (tmp / "nowhere.json").exists()


def test_skill_md_never_lets_user_argument_text_reach_a_bang_shell_command():
    text = (ROOT / "plugins" / "odd-claude" / "skills" / "odd-setup" / "SKILL.md").read_text(encoding="utf-8")
    bang = [line for line in text.split("\n") if "!`" in line]
    assert bang, "expects at least one ! injection"
    for line in bang:
        assert not re.search(r"\$ARGUMENTS|\$\{?ARGUMENTS|\$\d|\$\{?\d|\$\{?[A-Za-z_]+\[|\$name", line), line
        for m in re.finditer(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", line):
            assert m.group(1) in ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA"), f"unexpected variable {m.group(1)} in: {line}"
    # the model-run commands must only use a whitelisted mode, never raw $ARGUMENTS
    runs = [line for line in text.split("\n") if "dist/cli/setup.js" in line or "odd-claude setup" in line]
    assert not re.search(r"\$ARGUMENTS", "\n".join(runs))
