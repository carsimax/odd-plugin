"""Ported from v9 lib/status.spec.ts (the CLI cases belong to Phase 5)."""
import json
import os

from odd_claude.lib.state import StateOptions, list_session_ids, write_session_state
from odd_claude.lib.status import ROADMAP_PHASE, StatusDeps, collect_status, render_status


def deps(env, **kw):
    return StatusDeps(plugin_version="0.1.0", env=env, hooks=lambda: ["SessionStart"], **kw)


def test_list_session_ids_newest_first_and_empty_when_dir_missing(tmp_path):
    assert list_session_ids(StateOptions(data_dir=str(tmp_path / "nope"))) == []
    o = StateOptions(data_dir=str(tmp_path))
    write_session_state("old", {}, o)
    write_session_state("new", {}, o)
    os.utime(tmp_path / "sessions" / "old.json", (1, 1))
    assert list_session_ids(o) == ["new", "old"]


def test_status_with_state_session_id_from_env_wins_over_latest(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    write_session_state("a", {"startedAt": "2026-01-01T00:00:00Z", "source": "startup"}, o)
    write_session_state("b", {"startedAt": "2026-02-02T00:00:00Z", "source": "resume"}, o)
    s = collect_status(deps({"CLAUDE_PLUGIN_DATA": str(tmp_path), "CLAUDE_SESSION_ID": "a"}))
    assert s["dataDir"] == str(tmp_path) and s["session"]["id"] == "a" and s["session"]["origin"] == "env"
    assert s["session"]["state"]["source"] == "startup" and s["hooks"] == ["SessionStart"]
    assert s["roadmapPhase"] == ROADMAP_PHASE == "v5.3: harness research, done-when lint and verifier calibration shipped"
    assert render_status(s) == (
        f'odd-claude 0.1.0\ndata dir: {tmp_path}\nsession: a (env) startedAt="2026-01-01T00:00:00Z" source="startup"\n'
        f"hooks: SessionStart\nroadmap: {ROADMAP_PHASE}"
    )


def test_status_falls_back_to_the_latest_session_and_flag_wins(tmp_path):
    write_session_state("a", {"n": 1}, StateOptions(data_dir=str(tmp_path)))
    s = collect_status(deps({"CLAUDE_PLUGIN_DATA": str(tmp_path)}))
    assert (s["session"]["id"], s["session"]["origin"]) == ("a", "latest")
    f = collect_status(deps({"CLAUDE_PLUGIN_DATA": str(tmp_path), "CLAUDE_SESSION_ID": "e"}, session_id="x"))
    assert (f["session"]["id"], f["session"]["origin"], f["session"]["state"]) == ("x", "flag", {})
    assert "session: x (flag) no state recorded" in render_status(f)
    assert "hooks: none" in render_status({**f, "hooks": []})


def test_status_without_state_or_data_dir_no_session_no_writes(tmp_path):
    e = collect_status(deps({"CLAUDE_PLUGIN_DATA": str(tmp_path)}))
    assert (e["session"]["id"], e["session"]["origin"]) == (None, "none")
    assert "session: none" in render_status(e)
    u = collect_status(deps({"ODD_CLAUDE_HOME": str(tmp_path / "home")}))
    assert u["dataDir"] == str(tmp_path / "home" / "data") and u["session"]["id"] is None
    assert collect_status(deps({"ODD_CLAUDE_DATA": "/o/d", "CLAUDE_PLUGIN_DATA": "/p/d"}))["dataDir"] == "/o/d"
    assert os.listdir(tmp_path) == []


def test_report_shape_is_json_serialisable_with_v9_keys():
    s = collect_status(deps({"ODD_CLAUDE_DATA": "/nonexistent/x"}))
    assert sorted(json.loads(json.dumps(s))) == ["dataDir", "hooks", "pluginVersion", "roadmapPhase", "schema", "session"]
    assert s["schema"] == 1


def test_render_orders_state_keys_like_object_keys(tmp_path):
    write_session_state("a", {"z": 1, "2": True, "1": None}, StateOptions(data_dir=str(tmp_path)))
    out = render_status(collect_status(deps({"ODD_CLAUDE_DATA": str(tmp_path)}, session_id="a")))
    assert "session: a (flag) 1=null 2=true z=1" in out


def test_session_id_empty_string_is_ignored(tmp_path):
    write_session_state("y", {"source": "resume"}, StateOptions(data_dir=str(tmp_path)))
    s = collect_status(deps({"ODD_CLAUDE_DATA": str(tmp_path)}, session_id=""))
    assert (s["session"]["id"], s["session"]["origin"]) == ("y", "latest")
