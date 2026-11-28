"""Differential: lib/setup-fs against v9 dist/lib/setup-fs.js. Each scenario builds two identical sandboxes (mktemp-style tmp_path dirs, never the
real `~/.claude`), runs the same steps with v9 (a small node script: a Date cannot cross the oracle) and with Python, and compares every result
and the resulting file tree (kind, mode, content, link target). Paths and temp-file names are masked."""
import json
import os
import re
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from odd_claude.lib import setup_fs as fs

from .v9_oracle import DIST_LIB, needs_v9

pytestmark = needs_v9

IS_ROOT = hasattr(os, "getuid") and os.getuid() == 0
SAMPLE = '{\n  "env": {"K": "secret"},\n  "permissions": {"allow": ["Bash(ls)"], "defaultMode": "default"}\n}\n'
KEY = "de" + "ny"
_JS = r"""
const [url, payload] = process.argv.slice(1);
const m = await import(url);
const out = [];
for (const s of JSON.parse(payload)) {
  const o = { settingsPath: s.settings, dataDir: s.data, ...(s.now ? { now: new Date(s.now) } : {}) };
  let r;
  try {
    switch (s.fn) {
      case "applyMode": r = m.applyMode({ ...o, mode: s.mode }); break;
      case "applyRestore": r = m.applyRestore({ ...o, backup: s.backup }); break;
      case "planRestore": r = m.planRestore({ ...o, backup: s.backup }); if (r.content) r.content = r.content.toString("utf8"); break;
      case "planDeny": r = m.planDeny({ ...o, action: s.action }); break;
      case "applyDenyProfile": r = m.applyDenyProfile({ ...o, action: s.action }); break;
      case "listBackups": r = m.listBackups(s.data); break;
      case "readDenyOwned": r = m.readDenyOwned(s.data); break;
      case "backupsDir": r = m.backupsDir(s.data); break;
      case "resolveTarget": r = m.resolveTarget(s.settings); break;
      case "notWritable": r = m.notWritable(s.settings) ?? null; break;
      case "fileMode": r = m.fileMode(s.settings) ?? null; break;
      case "lstatDangling": r = m.lstatDangling(s.settings, s.resolved); break;
    }
  } catch (e) { r = { throws: e.message }; }
  out.push(r === undefined ? null : r);
}
process.stdout.write(JSON.stringify(out));
"""


def dt(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def py_step(s):
    o = fs.SetupOptions(s["settings"], s["data"], dt(s["now"]) if s.get("now") else None)
    try:
        match s["fn"]:
            case "applyMode":
                return drop(fs.apply_mode(o, s["mode"]).__dict__)
            case "applyRestore":
                return drop(fs.apply_restore(o, s.get("backup")).__dict__)
            case "planRestore":
                p = fs.plan_restore(o, s.get("backup"))
                return {"ok": False, "error": p.error} if not p.ok else {"ok": True, "changed": p.changed, "diff": p.diff, "backupPath": p.backup_path, "content": p.content.decode("utf-8", "replace")}
            case "planDeny" | "applyDenyProfile":
                if s["fn"] == "applyDenyProfile":
                    return drop(fs.apply_deny_profile(o, s["action"]).__dict__)
                p = fs.plan_deny(o, s["action"])
                return {"ok": False, "error": p.error} if not p.ok else {"ok": True, "changed": p.changed, "before": p.before, "after": p.after, "diff": p.diff, "owned": p.owned, "target": p.target}
            case "listBackups":
                return fs.list_backups(s["data"])
            case "readDenyOwned":
                return fs.read_deny_owned(s["data"])
            case "backupsDir":
                return fs.backups_dir(s["data"])
            case "resolveTarget":
                t = fs.resolve_target(s["settings"])
                return {"ok": True, "path": t.path} if t.ok else {"ok": False, "error": t.error}
            case "notWritable":
                return fs.not_writable(s["settings"])
            case "fileMode":
                return fs.file_mode(s["settings"])
            case "lstatDangling":
                return fs.lstat_dangling(s["settings"], s["resolved"])
    except Exception as e:  # noqa: BLE001
        return {"throws": fs.error_message(e)}


def drop(d):
    out = {}
    for k, v in d.items():
        if v is not None:
            out["backupPath" if k == "backup_path" else k] = v
    return out


def mask(text: str, root: Path) -> str:
    text = text.replace(str(root), "<R>").replace(os.path.realpath(root), "<R>")
    text = re.sub(r"valid JSON \(.*?\); refusing", "valid JSON (<parser>); refusing", text)  # V8 vs Python parser text: the one intended difference
    return re.sub(r"\.\d+\.\d+\.tmp", ".<T>.tmp", text)


def snapshot(root: Path) -> dict:
    snap = {}
    for dirpath, dirs, files in os.walk(root):
        for name in [*dirs, *files]:
            p = Path(dirpath, name)
            st = p.lstat()
            rel = str(p.relative_to(root))
            if stat.S_ISLNK(st.st_mode):
                snap[rel] = ["link", mask(os.readlink(p), root)]
            elif stat.S_ISDIR(st.st_mode):
                snap[rel] = ["dir", stat.S_IMODE(st.st_mode)]
            else:
                try:
                    body = mask(p.read_bytes().decode("utf-8", "replace"), root)
                except PermissionError:
                    body = "<unreadable>"
                snap[rel] = ["file", stat.S_IMODE(st.st_mode), body]
    return snap


def steps_for(root: Path, steps: list[dict]) -> list[dict]:
    return [{"settings": str(root / "settings.json"), "data": str(root / "data"), **s} for s in steps]


def compare(tmp_path, build, steps):
    a, b = tmp_path / "v9", tmp_path / "py"
    for r in (a, b):
        r.mkdir()
        build(r)
    r9 = subprocess.run(["node", "--input-type=module", "-e", _JS, (DIST_LIB / "setup-fs.js").as_uri(), json.dumps(steps_for(a, steps))], capture_output=True, text=True, encoding="utf-8", check=True)
    want = json.loads(mask(r9.stdout, a))
    got = json.loads(mask(json.dumps([py_step(s) for s in steps_for(b, steps)]), b))
    assert got == want
    assert snapshot(b) == snapshot(a)


def n(i):
    return f"2026-11-18T17:00:0{i}.123Z"


def plain(r, text=SAMPLE, mode=None):
    (r / "settings.json").write_text(text)
    if mode is not None:
        os.chmod(r / "settings.json", mode)


def nothing(r):
    pass


MODE_STEPS = [{"fn": "applyMode", "mode": "plan", "now": n(1)}, {"fn": "listBackups"}, {"fn": "planRestore"}, {"fn": "applyRestore", "now": n(2)}, {"fn": "listBackups"}, {"fn": "readDenyOwned"}, {"fn": "backupsDir"}]


@pytest.mark.parametrize("name, build", [
    ("plain", plain), ("mode-0600", lambda r: plain(r, mode=0o600)), ("mode-0640", lambda r: plain(r, mode=0o640)), ("tabs", lambda r: plain(r, SAMPLE.replace("  ", "\t"))),
    ("same-value", lambda r: plain(r, SAMPLE.replace('"default"', '"plan"'))), ("invalid-json", lambda r: plain(r, "{ nope")), ("missing", nothing),
    ("not-object", lambda r: plain(r, "[]")), ("perm-not-object", lambda r: plain(r, '{"permissions": 5}')), ("crlf", lambda r: plain(r, SAMPLE.replace("\n", "\r\n"))),
])
def test_apply_mode_restore_round_trip_equals_v9(tmp_path, name, build):
    compare(tmp_path, build, MODE_STEPS)


def test_modes_and_names_equal_v9(tmp_path):
    steps = [{"fn": "applyMode", "mode": m, "now": n(i)} for i, m in enumerate(["bypassPermissions", "yolo", "", "auto", "auto", "default"])]
    compare(tmp_path, plain, steps)


def test_two_backups_in_the_same_millisecond_get_a_numeric_suffix_like_v9(tmp_path):
    steps = [{"fn": "applyMode", "mode": m, "now": n(1)} for m in ("plan", "auto", "acceptEdits", "default")] + [{"fn": "listBackups"}]
    compare(tmp_path, plain, steps)


def test_restore_named_unknown_and_traversal_equal_v9(tmp_path):
    steps = [{"fn": "applyMode", "mode": "plan", "now": n(1)}, {"fn": "applyMode", "mode": "auto", "now": n(2)}]
    steps += [{"fn": f, "backup": b, "now": n(5)} for f in ("planRestore", "applyRestore") for b in ("settings.20261118T170001123Z.json", "../../etc/passwd", "settings.nope.json", "../x", "", "settings.20261118T170001123Z.json\n")]
    steps += [{"fn": "applyRestore", "now": n(6)}, {"fn": "applyRestore", "now": n(7)}]
    compare(tmp_path, plain, steps)


def test_restore_with_no_backups_and_a_corrupt_backup_equal_v9(tmp_path):
    def junk(r):
        plain(r)
        (r / "data" / "backups").mkdir(parents=True)
        (r / "data" / "backups" / "settings.20260101T000000000Z.json").write_text("{ not json")
        (r / "data" / "backups" / "settings.20250101T000000000Z.json").write_text('{"a": 1}')
        (r / "data" / "backups" / "notes.txt").write_text("x")
        (r / "data" / "backups" / "settings.x.json\n").write_text("{}")

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    compare(tmp_path / "a", plain, [{"fn": "planRestore"}, {"fn": "applyRestore"}, {"fn": "listBackups"}])
    compare(tmp_path / "b", junk, [{"fn": "listBackups"}, {"fn": "planRestore"}, {"fn": "applyRestore"}, {"fn": "planRestore", "backup": "settings.20250101T000000000Z.json"}, {"fn": "applyRestore", "backup": "settings.20250101T000000000Z.json", "now": n(1)}])


def test_restore_over_a_missing_settings_file_equals_v9(tmp_path):
    def build(r):
        (r / "data" / "backups").mkdir(parents=True)
        (r / "data" / "backups" / "settings.20250101T000000000Z.json").write_text('{"a": 1}\n')

    compare(tmp_path, build, [{"fn": "planRestore"}, {"fn": "applyRestore", "now": n(1)}, {"fn": "listBackups"}])


def test_symlinks_and_directories_equal_v9(tmp_path):
    def link(r):
        (r / "dotfiles").mkdir()
        (r / "dotfiles" / "real.json").write_text(SAMPLE)
        os.symlink(r / "dotfiles" / "real.json", r / "settings.json")

    def chain(r):
        link(r)
        os.rename(r / "settings.json", r / "hop.json")
        os.symlink(r / "hop.json", r / "settings.json")

    def dangling(r):
        os.symlink(r / "nowhere.json", r / "settings.json")

    def as_dir(r):
        (r / "settings.json").mkdir()

    def loop(r):
        os.symlink(r / "settings.json", r / "settings.json")

    def under_file(r):
        (r / "settings.json").write_text("x")

    for name, build in (("link", link), ("chain", chain), ("dangling", dangling), ("dir", as_dir), ("loop", loop)):
        sub = tmp_path / name
        sub.mkdir()
        compare(sub, build, [*MODE_STEPS, {"fn": "resolveTarget"}, {"fn": "notWritable"}, {"fn": "fileMode"}, {"fn": "planDeny", "action": "install"}, {"fn": "applyDenyProfile", "action": "install", "now": n(3)}])


@pytest.mark.skipif(IS_ROOT, reason="root can write read-only files")
def test_read_only_and_unreadable_settings_equal_v9(tmp_path):
    for i, mode in enumerate((0o400, 0o000, 0o444)):
        sub = tmp_path / str(i)
        sub.mkdir()
        try:
            compare(sub, lambda r, m=mode: plain(r, mode=m), [*MODE_STEPS, {"fn": "notWritable"}, {"fn": "fileMode"}, {"fn": "applyDenyProfile", "action": "install", "now": n(3)}, {"fn": "planDeny", "action": "remove"}])
        finally:
            for r in sub.iterdir():
                if (r / "settings.json").exists():
                    os.chmod(r / "settings.json", 0o600)


def test_lstat_dangling_equals_v9(tmp_path):
    def build(r):
        os.symlink(r / "nowhere", r / "settings.json")
        (r / "plain.json").write_text("{}")
        os.symlink(r / "plain.json", r / "ok.json")

    for i, resolved in enumerate(("/nonexistent-x", "/", "/etc/hosts")):
        sub = tmp_path / str(i)
        sub.mkdir()
        compare(sub, build, [{"fn": "lstatDangling", "resolved": resolved}])


DENY_STATES = {
    "fresh": nothing, "plain": plain, "foreign-rule": lambda r: plain(r, json.dumps({"permissions": {KEY: ["Bash(rm -rf /)"]}}, indent=2) + "\n"),
    "has-one": lambda r: plain(r, json.dumps({"permissions": {KEY: ["Bash(git push *)", "Bash(mine)"]}})), "not-array": lambda r: plain(r, '{"permissions":{"%s":"x"}}' % KEY),
    "invalid": lambda r: plain(r, "{ nope"), "mode-0600": lambda r: plain(r, mode=0o600),
}
DENY_STEPS = [
    {"fn": "planDeny", "action": "install"}, {"fn": "applyDenyProfile", "action": "install", "now": n(1)}, {"fn": "readDenyOwned"}, {"fn": "applyDenyProfile", "action": "install", "now": n(2)},
    {"fn": "planDeny", "action": "remove"}, {"fn": "applyDenyProfile", "action": "remove", "now": n(3)}, {"fn": "readDenyOwned"}, {"fn": "applyDenyProfile", "action": "remove", "now": n(4)},
    {"fn": "applyDenyProfile", "action": "bogus", "now": n(5)}, {"fn": "applyDenyProfile", "action": "install", "now": n(6)}, {"fn": "applyRestore", "now": n(7)}, {"fn": "readDenyOwned"},
    {"fn": "applyDenyProfile", "action": "remove", "now": n(8)}, {"fn": "listBackups"},
]


@pytest.mark.parametrize("name", list(DENY_STATES))
def test_deny_profile_apply_plan_and_ownership_equal_v9(tmp_path, name):
    compare(tmp_path, DENY_STATES[name], DENY_STEPS)


def test_corrupt_or_foreign_plugin_state_equals_v9(tmp_path):
    for i, content in enumerate(['{"version":1,"sessionId":"setup","data":{"backups":"x","denyProfileOwned":["a",1,"Bash(git push)"],"keep":1}}', "not json", '{"version":2,"data":{"denyProfileOwned":["a"]}}', '{"version":1,"data":[]}']):
        sub = tmp_path / str(i)
        sub.mkdir()

        def build(r, c=content):
            plain(r)
            (r / "data").mkdir()
            (r / "data" / "setup.json").write_text(c)

        compare(sub, build, [{"fn": "readDenyOwned"}, {"fn": "applyMode", "mode": "plan", "now": n(1)}, {"fn": "applyDenyProfile", "action": "install", "now": n(2)}, {"fn": "applyRestore", "now": n(3)}, {"fn": "readDenyOwned"}])


def test_ownership_record_failure_and_backup_write_failure_equal_v9(tmp_path):
    def state_is_dir(r):
        plain(r)
        (r / "data" / "setup.json").mkdir(parents=True)

    def backups_is_file(r):
        plain(r)
        (r / "data").mkdir()
        (r / "data" / "backups").write_text("x")

    for name, build in (("state-dir", state_is_dir), ("backups-file", backups_is_file)):
        sub = tmp_path / name
        sub.mkdir()
        compare(sub, build, [{"fn": "applyDenyProfile", "action": "install", "now": n(1)}, {"fn": "applyMode", "mode": "plan", "now": n(2)}, {"fn": "listBackups"}, {"fn": "applyRestore", "now": n(3)}])


def test_a_missing_settings_with_a_data_dir_error_equals_v9(tmp_path):
    def build(r):
        (r / "data").write_text("a file, not a dir")

    compare(tmp_path, build, [{"fn": "applyMode", "mode": "plan", "now": n(1)}, {"fn": "applyDenyProfile", "action": "install", "now": n(2)}, {"fn": "listBackups"}])
