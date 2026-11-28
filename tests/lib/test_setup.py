"""Port of v9 lib/setup.spec.ts (pure settings logic plus the apply/restore write path)."""
import hashlib
import json
import os
import re
from datetime import datetime, timezone

from odd_claude.lib.setup import MODES, plan_mode_change, unified_diff
from odd_claude.lib.setup_fs import apply_mode, apply_restore, list_backups, plan_restore, SetupOptions

SAMPLE = """{
  "env": { "FOO": "bar" },
  "permissions": {
    "allow": ["Bash(git status)"],
    "de%s": ["Read(.env)"],
    "ask": ["Bash(rm:*)"],
    "defaultMode": "default"
  },
  "hooks": { "Stop": [{ "hooks": [{ "type": "command", "command": "echo hi" }] }] },
  "model": "opus"
}
""" % "ny"


def at(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


class Box:
    def __init__(self, tmp_path):
        self.dir = str(tmp_path)
        self.settings = os.path.join(self.dir, "settings.json")
        self.data = os.path.join(self.dir, "data")

    def opts(self, now=None):
        return SetupOptions(self.settings, self.data, now)

    def write(self, text=SAMPLE):
        with open(self.settings, "w", encoding="utf-8") as f:
            f.write(text)

    def sha(self, p=None):
        return hashlib.sha256(open(p or self.settings, "rb").read()).hexdigest()

    def tmps(self, d):
        return [f for f in os.listdir(d) if f.endswith(".tmp")]


def test_modes_are_exactly_default_accept_edits_auto_plan_bypass_permissions():
    assert list(MODES) == ["default", "acceptEdits", "auto", "plan", "bypassPermissions"]


def test_plan_preserves_every_unrelated_key_and_only_changes_default_mode():
    p = plan_mode_change(SAMPLE, "plan")
    assert p.ok and p.changed
    before, after = json.loads(SAMPLE), json.loads(p.after)
    assert after["permissions"]["defaultMode"] == "plan"
    before["permissions"]["defaultMode"] = "plan"
    assert after == before
    assert re.search(r'^-.*"defaultMode": "default"', p.diff, re.M)
    assert re.search(r'^\+.*"defaultMode": "plan"', p.diff, re.M)


def test_plan_creates_permissions_when_absent_keeping_other_keys():
    p = plan_mode_change('{"model":"opus","env":{"A":"1"}}', "acceptEdits")
    assert p.ok
    assert json.loads(p.after) == {"model": "opus", "env": {"A": "1"}, "permissions": {"defaultMode": "acceptEdits"}}
    assert list(json.loads(p.after)) == ["model", "env", "permissions"]


def test_plan_is_idempotent_same_value_means_no_changes():
    p = plan_mode_change(SAMPLE, "default")
    assert p.ok and not p.changed and p.diff == "no changes" and p.after == SAMPLE


def test_plan_rejects_invalid_modes_with_a_clear_error():
    for bad in ["yolo", "", "PLAN", "bypasspermissions"]:
        p = plan_mode_change(SAMPLE, bad)
        assert not p.ok
        assert p.error == f'invalid mode "{bad}"; valid modes: default, acceptEdits, auto, plan, bypassPermissions'


def test_plan_refuses_invalid_json_non_object_roots_and_non_object_permissions():
    for bad in ["{ nope", "[]", "null", '{"permissions": []}', '{"permissions": "x"}', '{"permissions": null}', "NaN", ""]:
        assert not plan_mode_change(bad, "plan").ok, bad
    assert plan_mode_change("[]", "plan").error == "settings file is not a JSON object; refusing to touch it"
    assert plan_mode_change('{"permissions": []}', "plan").error == "settings `permissions` is not an object; refusing to touch it"
    assert re.fullmatch(r"settings file is not valid JSON \(.+\); refusing to touch it", plan_mode_change("{ nope", "plan").error)


def test_plan_on_a_missing_file_proposes_a_minimal_file():
    p = plan_mode_change(None, "auto", "/x/settings.json")
    assert p.ok and p.changed and p.before is None
    assert p.after == '{\n  "permissions": {\n    "defaultMode": "auto"\n  }\n}\n'
    assert p.diff.startswith("--- /dev/null\n+++ /x/settings.json\n@@ -1,0 +1,5 @@\n+{")


def test_unified_diff_marks_removed_and_added_lines_and_says_no_changes_when_equal():
    assert unified_diff("a\n", "a\n", "x", "y") == "no changes"
    d = unified_diff("a\nb\nc\n", "a\nB\nc\n", "x", "y")
    assert d == "--- x\n+++ y\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c"
    far = unified_diff("\n".join(map(str, range(20))) + "\n", "\n".join(map(str, range(20))).replace("10", "ten") + "\n", "a", "b")
    assert far.count("@@") == 2 and "-10" in far and "+ten" in far


def test_dry_run_style_planning_writes_nothing_plan_is_pure(tmp_path):
    b = Box(tmp_path)
    b.write()
    before = b.sha()
    plan_mode_change(open(b.settings, encoding="utf-8").read(), "plan")
    assert b.sha() == before and not os.path.exists(b.data)


def test_apply_creates_exactly_one_backup_with_the_original_bytes_and_valid_json_result(tmp_path):
    b = Box(tmp_path)
    b.write()
    r = apply_mode(b.opts(at("2026-11-18T17:00:00.123Z")), "plan")
    assert r.status == "applied" and len(list_backups(b.data)) == 1
    assert open(r.backup_path, encoding="utf-8").read() == SAMPLE
    assert r.backup_path.endswith(os.path.join("backups", "settings.20261118T170000123Z.json"))
    assert json.load(open(b.settings))["permissions"]["defaultMode"] == "plan"
    state = json.load(open(os.path.join(b.data, "setup.json")))
    assert state["data"]["lastBackup"] == r.backup_path and state["data"]["backups"] == [r.backup_path]
    assert b.tmps(b.dir) == [] and b.tmps(os.path.join(b.data, "backups")) == [] and b.tmps(b.data) == []


def test_apply_with_the_same_value_is_a_noop_no_write_no_backup_mtime_unchanged(tmp_path):
    b = Box(tmp_path)
    b.write()
    os.utime(b.settings, (1000, 1000))
    mtime, before = os.stat(b.settings).st_mtime_ns, b.sha()
    r = apply_mode(b.opts(), "default")
    assert r.status == "unchanged" and r.diff == "no changes"
    assert os.stat(b.settings).st_mtime_ns == mtime and b.sha() == before and list_backups(b.data) == []


def test_apply_with_an_invalid_mode_errors_and_leaves_the_file_and_backups_untouched(tmp_path):
    b = Box(tmp_path)
    b.write()
    before = b.sha()
    r = apply_mode(b.opts(), "yolo")
    assert r.status == "error" and "invalid mode" in r.error and r.diff == "no changes"
    assert b.sha() == before and list_backups(b.data) == [] and not os.path.exists(b.data)


def test_apply_refuses_an_invalid_json_file_and_changes_nothing(tmp_path):
    b = Box(tmp_path)
    b.write("{ not json")
    before = b.sha()
    r = apply_mode(b.opts(), "plan")
    assert r.status == "error" and "not valid JSON" in r.error
    assert b.sha() == before and list_backups(b.data) == []


def test_apply_on_a_missing_settings_file_creates_a_minimal_file_and_no_backup(tmp_path):
    b = Box(tmp_path)
    r = apply_mode(b.opts(), "auto")
    assert r.status == "applied" and r.backup_path is None
    assert json.load(open(b.settings)) == {"permissions": {"defaultMode": "auto"}}
    assert list_backups(b.data) == []


def test_restore_round_trips_to_the_original_bytes_showing_a_diff_first_and_backs_up_the_current_file(tmp_path):
    b = Box(tmp_path)
    b.write()
    original = b.sha()
    apply_mode(b.opts(at("2026-11-18T17:00:00.000Z")), "plan")
    assert b.sha() != original
    plan = plan_restore(b.opts())
    assert plan.ok and plan.changed
    assert re.search(r'^-.*"defaultMode": "plan"', plan.diff, re.M) and re.search(r'^\+.*"defaultMode": "default"', plan.diff, re.M)
    assert f"+++ {b.settings} (restored from settings.20261118T170000000Z.json)" in plan.diff
    assert len(list_backups(b.data)) == 1, "planning writes nothing"
    r = apply_restore(b.opts(at("2026-11-18T17:00:01.000Z")))
    assert r.status == "applied" and b.sha() == original
    assert len(list_backups(b.data)) == 2, "pre-restore state is backed up too"
    assert b.tmps(b.dir) == []


def test_restore_accepts_a_named_backup_and_rejects_path_traversal_and_unknown_names(tmp_path):
    b = Box(tmp_path)
    b.write()
    a = apply_mode(b.opts(at("2026-11-18T17:00:00.000Z")), "plan")
    apply_mode(b.opts(at("2026-11-18T17:00:05.000Z")), "auto")
    name = os.path.basename(a.backup_path)
    assert plan_restore(b.opts(), name).ok
    for bad in ["../../etc/passwd", "settings.nope.json", f"{name}\n"]:
        p = plan_restore(b.opts(), bad)
        assert not p.ok and p.error.startswith(f'unknown backup "{bad}"; available: settings.')
    before = b.sha()
    r = apply_restore(b.opts(), "../x")
    assert r.status == "error" and b.sha() == before


def test_restore_with_no_backups_errors_and_changes_nothing(tmp_path):
    b = Box(tmp_path)
    b.write()
    before = b.sha()
    r = apply_restore(b.opts())
    assert r.status == "error" and r.error == "no backups to restore" and b.sha() == before
    assert plan_restore(b.opts(), "x.json").error == 'unknown backup "x.json"; available: none'
