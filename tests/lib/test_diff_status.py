"""Differential test: Python lib/status.py against compiled v9 on the same state."""
import json
import os
import subprocess

from odd_claude.lib.state import StateOptions, write_session_state
from odd_claude.lib.status import ROADMAP_PHASE, StatusDeps, collect_status, render_status

from .v9_oracle import DIST_LIB, needs_v9, v9_many

pytestmark = needs_v9

_NODE = """
const m = await import(process.argv[1]);
const [env, hooks, sid] = JSON.parse(process.argv[2]);
process.stdout.write(JSON.stringify(m.collectStatus({ pluginVersion: "9.9", env, hooks: () => hooks, ...(sid === null ? {} : { sessionId: sid }) })));
"""


def _v9_collect(env, hooks, sid):
    r = subprocess.run(["node", "--input-type=module", "-e", _NODE, (DIST_LIB / "status.js").as_uri(), json.dumps([env, hooks, sid])],
                       capture_output=True, text=True, check=True, env={k: v for k, v in os.environ.items() if not k.startswith(("ODD_CLAUDE", "CLAUDE_"))})
    return json.loads(r.stdout)


def test_collect_status_matches_v9(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    write_session_state("a", {"startedAt": "2026-01-01T00:00:00Z", "source": "startup", "n": 1.5, "z": [1, {"k": None}]}, o)
    write_session_state("b", {"2": True, "1": "xé", "k": {}}, o)
    os.utime(tmp_path / "sessions" / "a.json", (1, 1))
    d = str(tmp_path)
    cases = [
        ({"CLAUDE_PLUGIN_DATA": d}, ["SessionStart"], None),
        ({"ODD_CLAUDE_DATA": d, "CLAUDE_SESSION_ID": "a"}, [], None),
        ({"ODD_CLAUDE_DATA": d, "CLAUDE_SESSION_ID": "a"}, ["A", "B"], "b"),
        ({"ODD_CLAUDE_DATA": d, "CLAUDE_SESSION_ID": ""}, ["A"], ""),
        ({"ODD_CLAUDE_DATA": d, "CLAUDE_SESSION_ID": "missing"}, [], None),
        ({"ODD_CLAUDE_DATA": d}, [], "zz"),
        ({"ODD_CLAUDE_DATA": str(tmp_path / "empty")}, [], None),
        ({"ODD_CLAUDE_HOME": d}, [], None),
        ({"ODD_CLAUDE_DATA": "/o/d", "CLAUDE_PLUGIN_DATA": "/p/d"}, [], None),
        ({"ODD_CLAUDE_DATA": "", "CLAUDE_PLUGIN_DATA": "/p/d"}, [], None),
    ]
    for env, hooks, sid in cases:
        py = collect_status(StatusDeps(plugin_version="9.9", env=env, hooks=lambda h=hooks: h, session_id=sid))
        assert py == _v9_collect(env, hooks, sid), (env, sid)
        assert list(py["session"]["state"]) == list(_v9_collect(env, hooks, sid)["session"]["state"])


def test_render_status_matches_v9(tmp_path):
    base = {"schema": 1, "pluginVersion": "1.2.3", "dataDir": "/d", "hooks": ["A", "B"], "roadmapPhase": ROADMAP_PHASE}
    sessions = [
        {"id": None, "origin": "none", "state": {}},
        {"id": "s", "origin": "flag", "state": {}},
        {"id": "s", "origin": "env", "state": {"b": 1, "a": "x", "n": None, "t": True, "l": [1, "2"], "o": {"k": 1.5}, "u": "é\U0001f600"}},
        {"id": "s", "origin": "latest", "state": {"10": 1, "2": 2, "z": 3, "01": 4}},
    ]
    reports = [{**base, "session": s, "hooks": h} for s in sessions for h in (["A", "B"], [])]
    assert [render_status(r) for r in reports] == v9_many("status", "renderStatus", [[r] for r in reports])


def test_roadmap_phase_matches_v9():
    r = _v9_collect({"ODD_CLAUDE_DATA": "/nonexistent-x"}, [], None)
    assert r["roadmapPhase"] == ROADMAP_PHASE
