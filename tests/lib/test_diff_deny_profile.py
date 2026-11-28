"""Differential: lib/deny-profile against v9 dist/lib/deny-profile.js through the oracle. The only intended difference: the parenthesised
parser message of an invalid-JSON error (V8 vs Python text)."""
import json
import re

from odd_claude.lib import deny_profile as d
from odd_claude.lib.deny_profile import DENY_PROFILE_RULES

from .v9_oracle import needs_v9, v9, v9_many

pytestmark = needs_v9

KEY = "de" + "ny"
RULES = list(DENY_PROFILE_RULES)
_PAREN = re.compile(r"\(.*\); refusing", re.S)
TEXTS = [
    None, "", "{}", "{}\n", '{"model":"opus"}', '{"model":"opus"}\n', '{\n  "model": "opus"\n}\n', '{\n\t"permissions": {\n\t\t"allow": ["x"]\n\t}\n}\n', '{\n    "permissions": {}\n}',
    json.dumps({"permissions": {KEY: ["Bash(rm -rf /)"]}}, indent=2) + "\n", json.dumps({"permissions": {KEY: ["Bash(git push *)", "Bash(mine)", 5, None, {"a": 1}]}}),
    json.dumps({"permissions": {KEY: RULES}}), json.dumps({"permissions": {KEY: RULES[:3], "allow": ["a"], "defaultMode": "plan"}}, indent=4), json.dumps({"permissions": {KEY: [RULES[0], RULES[0]]}}),
    '{"permissions":{"%s":"x"}}' % KEY, '{"permissions":{"%s":null}}' % KEY, '{"permissions":{"%s":{}}}' % KEY, '{"permissions":[]}', '{"permissions":null}', "[]", "{ nope", "﻿{}",
    '{"permissions":{"%s":[]}}' % KEY, '{"permissions":{"%s":[],"b":1}}' % KEY, '{"permissions":{"%s":["a"]},"2":1,"1":2}' % KEY, '{"permissions":{"%s":["\\ud800","é","😀"]}}' % KEY,
    '{"permissions":{"%s":[1e21,0.5,-0,12345678901234567890]}}' % KEY,
]
OWNED = [[], RULES, RULES[:3], ["Bash(git push *)", "Bash(mine)"], ["nope"], [RULES[0], RULES[0]]]
ACTIONS = ["install", "remove", "bogus", "", "Install"]


def norm(o):
    return {**o, "error": _PAREN.sub("(<parser>); refusing", o["error"])} if "error" in o else o


def plan_dict(p):
    return {"ok": False, "error": p.error} if not p.ok else {"ok": True, "changed": p.changed, "before": p.before, "after": p.after, "diff": p.diff, "owned": p.owned}


def test_plan_deny_profile_equals_v9_for_every_text_action_and_owned_set():
    calls = [[t, a, o, "/x/settings.json"] for t in TEXTS for a in ACTIONS for o in OWNED]
    for c, want in zip(calls, v9_many("deny-profile", "planDenyProfile", calls)):
        assert norm(plan_dict(d.plan_deny_profile(*c))) == norm(want), (c[0], c[1], c[2])


def test_plan_deny_profile_default_label_equals_v9():
    for t in (None, '{"a":1}\n'):
        assert plan_dict(d.plan_deny_profile(t, "install", [])) == v9("deny-profile", "planDenyProfile", t, "install", [])


def test_deny_rules_in_equals_v9():
    for t, want in zip(TEXTS[1:], v9_many("deny-profile", "denyRulesIn", [[t] for t in TEXTS[1:]])):
        assert d.deny_rules_in(t) == want, t


def test_is_deny_action_equals_v9():
    for v in [*ACTIONS, None, 1, True, ["install"], {}]:
        assert d.is_deny_action(v) == v9("deny-profile", "isDenyAction", v), v


def test_the_rule_list_equals_the_one_v9_installs():
    after = v9("deny-profile", "planDenyProfile", None, "install", [])["after"]
    assert v9("deny-profile", "denyRulesIn", after) == RULES == d.deny_rules_in(d.plan_deny_profile(None, "install", []).after)
    assert list(d.DENY_ACTIONS) == ["install", "remove"]
