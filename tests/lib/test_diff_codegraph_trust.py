"""Differential test: Python lib/codegraph_trust.py against compiled v9 lib/codegraph-trust.js: same results, byte-identical persisted list."""
import json
import os

import pytest

from odd_claude.lib import codegraph_trust as t
from odd_claude.lib.state import StateOptions

from .v9_oracle import needs_v9, v9, v9_many

pytestmark = needs_v9

STATES = [
    None, {"projects": ["/a/proj", "/b"]}, {"projects": ["/a/proj", 5, None, ["x"], "/b/"]}, {"projects": "/a/proj"}, {"projects": None}, {}, [],
    {"projects": {"0": "/a/proj"}}, "text",
]


def seed(d, state, version=1):
    os.makedirs(d, exist_ok=True)
    if state is None:
        return
    with open(os.path.join(d, "codegraph-trust.json"), "w") as f:
        json.dump({"version": version, "sessionId": "codegraph-trust", "data": state}, f)


def test_list_and_is_trusted_over_stored_states(tmp_path):
    for n, state in enumerate(STATES):
        d = str(tmp_path / f"s{n}")
        seed(d, state)
        o = StateOptions(data_dir=d)
        assert t.list_trusted_projects(o) == v9("codegraph-trust", "listTrustedProjects", {"dataDir": d}), state
        cwds = ["/a/proj", "/a/proj/", "/b", "/b/", "/a/other", "/a/proj/../proj"]
        want = v9_many("codegraph-trust", "isTrustedProject", [[c, {}, {"dataDir": d}] for c in cwds])
        assert [t.is_trusted_project(c, {}, o) for c in cwds] == want, state
    bad = tmp_path / "bad"
    seed(str(bad), None)
    for raw in ("{nope", "", '{"version":2,"data":{"projects":["/a"]}}', '{"version":1.0,"data":{"projects":["/a"]}}'):
        (bad / "codegraph-trust.json").write_text(raw)
        assert t.list_trusted_projects(StateOptions(data_dir=str(bad))) == v9("codegraph-trust", "listTrustedProjects", {"dataDir": str(bad)}), raw


def test_no_data_dir_untrusted_and_ignored_env():
    cases = [["/x", {"ODD_CLAUDE_CODEGRAPH_WARMUP": "1"}, {"dataDir": "/nonexistent-odd-dir"}], ["/x", {}, {"env": {"ODD_CLAUDE_HOME": "/nonexistent-odd-home"}}],
             ["/x", {}, {"dataDir": "rel"}]]
    want = v9_many("codegraph-trust", "isTrustedProject", cases)
    got = [t.is_trusted_project(c, e, StateOptions(data_dir=o.get("dataDir"), env=o.get("env"))) for c, e, o in cases]
    assert got == want == [False, False, False]


@pytest.mark.parametrize("script", [
    [("trust", "/a/proj"), ("trust", "/a/proj"), ("trust", "/a/other/"), ("untrust", "/a/proj"), ("untrust", "/never"), ("trust", "/a/proj/x/..")],
    [("untrust", "/a")],
    [("trust", "/b"), ("untrust", "/b"), ("trust", "/b")],
])
def test_trust_untrust_sequences_write_identical_bytes(tmp_path, script):
    dv, dp = str(tmp_path / "v9"), str(tmp_path / "py")
    for step, (action, cwd) in enumerate(script):
        fn = "trustProject" if action == "trust" else "untrustProject"
        assert v9("codegraph-trust", fn, cwd, {"dataDir": dv}) is None
        (t.trust_project if action == "trust" else t.untrust_project)(cwd, StateOptions(data_dir=dp))
        assert open(os.path.join(dp, "codegraph-trust.json"), "rb").read() == open(os.path.join(dv, "codegraph-trust.json"), "rb").read(), (step, action, cwd)


def test_trust_over_a_malformed_store_and_relative_data_dir_error(tmp_path):
    dv, dp = str(tmp_path / "v9"), str(tmp_path / "py")
    for d in (dv, dp):
        seed(d, {"projects": ["/a", 5, "/b"]})
    v9("codegraph-trust", "trustProject", "/c", {"dataDir": dv})
    t.trust_project("/c", StateOptions(data_dir=dp))
    assert open(os.path.join(dp, "codegraph-trust.json"), "rb").read() == open(os.path.join(dv, "codegraph-trust.json"), "rb").read()
    want = v9("codegraph-trust", "trustProject", "/c", {"dataDir": "rel"})
    with pytest.raises(ValueError) as e:
        t.trust_project("/c", StateOptions(data_dir="rel"))
    assert want == {"__error__": str(e.value)}
