"""Differential: lib/setup (pure settings logic) against v9 dist/lib/setup.js through the oracle, `backupFileName` through a small node script
(a Date cannot cross the oracle). The only intended difference: the parenthesised parser message of an invalid-JSON error (V8 vs Python text)."""
import json
import re
import subprocess
from datetime import datetime, timezone

import pytest
from odd_claude.lib import setup as s
from odd_claude.lib.js import js_stringify

from .v9_oracle import DIST_LIB, needs_v9, v9, v9_many

pytestmark = needs_v9

BASE = '{\n  "env": {"A": "1"},\n  "permissions": {"allow": ["Bash(ls)"], "defaultMode": "default"},\n  "model": "opus"\n}\n'
TEXTS = [
    BASE, BASE.rstrip("\n"), BASE.replace("  ", "    "), BASE.replace("  ", "\t"), BASE.replace("\n", "\r\n"), BASE.replace("  ", " \t"), "{\n" + " " * 12 + '"a": 1\n}',
    "{}", "{}\n", '{"permissions":{}}', '{"permissions":{"defaultMode":"plan"}}', '{"permissions":{"defaultMode":5}}', '{"permissions":{"defaultMode":"plan","x":[1,2.50,1e21,-0,12345678901234567890]}}',
    '{"2":1,"1":2,"b":3,"permissions":{}}', '{"a":1,"a":2,"permissions":{"defaultMode":"x"}}', '{"é":"\\ud800 \\ud83d\\ude00   é","permissions":null}',
    '{"permissions": []}', '{"permissions": "x"}', "[]", "null", "1", '"s"', "", "  ", "{ nope", "{", '{"a":1,}', "NaN", '{"a":NaN}', '{"a":Infinity}', "﻿{}", "{}x", "[" * 3000,
    '{\n  "k": "v",\n\t"permissions": {}\n}', "{\n\n  \"a\": 1}", '{\n "a": 1}', '{\n\x1c"a": 1}', '{ \n 　"a": 1}', '{\r\n  "a": 1}',
]
MODES = ["default", "acceptEdits", "auto", "plan", "bypassPermissions", "yolo", "", "PLAN", "plan ", "bypasspermissions", 'a"b']
_PAREN = re.compile(r"\(.*\); refusing", re.S)


def norm(o):
    if isinstance(o, dict) and "error" in o:
        return {**o, "error": _PAREN.sub("(<parser>); refusing", o["error"])}
    return o


def plan_dict(p):
    return {"ok": False, "error": p.error} if not p.ok else {"ok": True, "changed": p.changed, "before": p.before, "after": p.after, "diff": p.diff}


def parsed_dict(p):
    return {"ok": False, "error": p.error} if not p.ok else {"ok": True, "root": js_stringify(p.root)}  # numbers beyond 2**53 cross the oracle as ints


def test_modes_and_warning_equal_v9():
    for m, want in zip(MODES, v9_many("setup", "modeWarning", [[m] for m in MODES])):
        assert s.mode_warning(m) == want, m
    for m, want in zip(MODES, v9_many("setup", "isMode", [[m] for m in MODES])):
        assert s.is_mode(m) == want, m
    assert [json.loads(json.dumps(m)) for m in s.MODES] == [m for m in MODES[:5]]
    for v in (None, 1, True, ["plan"], {"a": 1}):
        assert s.is_mode(v) == v9("setup", "isMode", v)


def test_is_object_equals_v9():
    for v in ({}, {"a": 1}, [], [1], None, 0, "x", True):
        assert s.is_object(v) == v9("setup", "isObject", v), v


@pytest.mark.parametrize("check", [True, False])
def test_parse_settings_equals_v9(check):
    for t, want in zip(TEXTS, v9_many("setup", "parseSettings", [[t, check] for t in TEXTS])):
        if want["ok"]:
            want = {**want, "root": js_stringify(want["root"])}
        assert norm(parsed_dict(s.parse_settings(t, check))) == norm(want), t[:60]


def test_current_mode_equals_v9():
    texts = [*TEXTS, None]
    for t, want in zip(texts, v9_many("setup", "currentMode", [[t] for t in texts])):
        assert s.current_mode(t) == want, t


def test_detect_indent_equals_v9():
    for t, want in zip(TEXTS, v9_many("setup", "detectIndent", [[t] for t in TEXTS])):
        assert s.detect_indent(t) == want, t[:60]


def test_plan_mode_change_equals_v9_for_every_text_and_mode():
    texts = [*TEXTS, None]
    calls = [[t, m, "/x/settings.json"] for t in texts for m in MODES]
    for c, want in zip(calls, v9_many("setup", "planModeChange", calls)):
        assert norm(plan_dict(s.plan_mode_change(c[0], c[1], c[2]))) == norm(want), c[:2]


def test_plan_mode_change_default_label_equals_v9():
    assert plan_dict(s.plan_mode_change(None, "plan")) == v9("setup", "planModeChange", None, "plan")


LINES = [
    ("", ""), ("", "a\n"), ("a\n", ""), ("a\n", "a\n"), ("a", "a\n"), ("a\nb\nc\n", "a\nB\nc\n"), ("\n", ""), ("\n\n", "\n"), ("a\n\nb", "a\nb"),
    ("\n".join(map(str, range(40))), "\n".join(map(str, range(40))).replace("20", "x").replace("35", "y")),
    ("\n".join(map(str, range(30))), "0\n" + "\n".join(map(str, range(5, 30)))),
    ("1\n2\n3\n4\n5\n6\n7\n8\n9\n", "1\n2\n3\nX\n5\n6\n7\n8\nY\n"), ("a\r\nb", "a\nb"), ("é\n😀", "é\n😀\n"), ("x\ny\nz\n", "z\ny\nx\n"),
]


@pytest.mark.parametrize("context", [3, 0, 1])
def test_unified_diff_equals_v9(context):
    calls = [[a, b, "A", "B (restored)", context] for a, b in LINES]
    for c, want in zip(calls, v9_many("setup", "unifiedDiff", calls)):
        assert s.unified_diff(c[0], c[1], c[2], c[3], context) == want, c[:2]
    assert s.unified_diff("a\nb\n", "a\nc\n", "x", "y") == v9("setup", "unifiedDiff", "a\nb\n", "x\n" if False else "a\nc\n", "x", "y")


def test_backup_file_name_equals_v9():
    dates = ["2026-11-18T17:00:00.123Z", "2026-01-01T00:00:00.000Z", "1999-12-31T23:59:59.999Z", "2026-11-18T17:00:00.007Z", "2026-02-29T00:00:00.000Z"[:0] or "2024-02-29T12:00:00.500Z"]
    js = (
        "const [url, payload] = process.argv.slice(1); const m = await import(url);"
        "process.stdout.write(JSON.stringify(JSON.parse(payload).map((d) => m.backupFileName(new Date(d)))));"
    )
    r = subprocess.run(["node", "--input-type=module", "-e", js, (DIST_LIB / "setup.js").as_uri(), json.dumps(dates)], capture_output=True, text=True, check=True)
    for d, want in zip(dates, json.loads(r.stdout)):
        assert s.backup_file_name(datetime.strptime(d, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)) == want, d


def test_backup_name_pattern_equals_v9_through_list_backups(tmp_path):
    """BACKUP_NAME_RE is a constant, so it is compared on names through the node regex `/^settings\\.[A-Za-z0-9-]+\\.json$/`."""
    names = ["settings.20261118T170000123Z.json", "settings.a-b.json", "settings..json", "settings.x.json\n", "settings.x_y.json", "settings.é.json", "Settings.x.json", "settings.x.json.bak", "settings.20261118T170000123Z-1.json", "xsettings.a.json"]
    js = "const re = /^settings\\.[A-Za-z0-9-]+\\.json$/; process.stdout.write(JSON.stringify(JSON.parse(process.argv[1]).map((n) => re.test(n))));"
    r = subprocess.run(["node", "-e", js, json.dumps(names)], capture_output=True, text=True, check=True)
    assert [bool(s.BACKUP_NAME_RE.match(n)) for n in names] == json.loads(r.stdout)
