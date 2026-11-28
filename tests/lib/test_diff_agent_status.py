"""Differential test: Python lib/agent_status.py against compiled v9 on the same inputs and an equal fresh data dir."""
import json
import os
import re

from odd_claude.lib.agent_status import agent_status_path, record_agent_status, write_agent_status
from odd_claude.lib.state import StateOptions

from .v9_oracle import needs_v9, v9, v9_many

pytestmark = needs_v9

IDS = ["s1", "sess-contract-0001", "a/b", "../x", "", "é", "\U0001f600", "x" * 200, "a.b"]


def test_agent_status_path_matches_v9(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    exp = v9_many("agent-status", "agentStatusPath", [[i, {"dataDir": str(tmp_path)}] for i in IDS])
    assert [agent_status_path(i, o) for i in IDS] == exp


def _norm(raw: str) -> str:
    return re.sub(r'"updatedAt": "[^"]+"', '"updatedAt": "T"', raw)


def test_write_agent_status_matches_v9_bytes_mode_and_error(tmp_path):
    cases = [("s1", "working", "/work/p"), ("s2", "idle", None), ("a/b", "ended", "/cé\U0001f600"), ("", "idle", ""), ("s1", "idle", "/x\x00\n")]
    for n, (sid, state, cwd) in enumerate(cases):
        d9, dp = tmp_path / f"v9{n}", tmp_path / f"py{n}"
        assert v9("agent-status", "writeAgentStatus", sid, state, cwd, {"dataDir": str(d9)}) is None
        write_agent_status(sid, state, cwd, StateOptions(data_dir=str(dp)))
        f9, fp = agent_status_path(sid, StateOptions(data_dir=str(d9))), agent_status_path(sid, StateOptions(data_dir=str(dp)))
        assert _norm(open(f9, encoding="utf-8").read()) == _norm(open(fp, encoding="utf-8").read())
        assert os.stat(f9).st_mode == os.stat(fp).st_mode
        assert os.stat(os.path.dirname(f9)).st_mode == os.stat(os.path.dirname(fp)).st_mode
        assert os.listdir(os.path.dirname(f9)) == os.listdir(os.path.dirname(fp))


def test_unsafe_status_dir_error_matches_v9(tmp_path):
    for kind in ("symlink", "file"):
        res = []
        for who in ("v9", "py"):
            d = tmp_path / kind / who
            d.mkdir(parents=True)
            if kind == "symlink":
                os.symlink(tmp_path, d / "status")
            else:
                (d / "status").write_text("x")
            if who == "v9":
                r = v9("agent-status", "writeAgentStatus", "s", "idle", "/c", {"dataDir": str(d)})
                res.append(r["__error__"].replace(str(d), "D"))
            else:
                try:
                    write_agent_status("s", "idle", "/c", StateOptions(data_dir=str(d)))
                    res.append(None)
                except OSError as e:
                    res.append(str(e).replace(str(d), "D"))
        assert res[0] == res[1] == "unsafe status dir: D/status"


def test_record_agent_status_matches_v9(tmp_path):
    inputs = [{}, {"session_id": ""}, {"session_id": 5}, {"session_id": "s"}, {"session_id": "t", "cwd": "/w"}, {"session_id": "u", "cwd": 7}, {"session_id": "v", "cwd": None}]
    for n, inp in enumerate(inputs):
        d9, dp = tmp_path / f"v9{n}", tmp_path / f"py{n}"
        assert v9("agent-status", "recordAgentStatus", inp, "working", {"dataDir": str(d9)}) is None
        record_agent_status(inp, "working", StateOptions(data_dir=str(dp)))
        l9 = sorted(p.name for p in d9.rglob("*")) if d9.exists() else []
        assert l9 == (sorted(p.name for p in dp.rglob("*")) if dp.exists() else [])
        if inp.get("session_id") and isinstance(inp["session_id"], str):
            a = json.loads(open(agent_status_path(inp["session_id"], StateOptions(data_dir=str(d9)))).read())
            b = json.loads(open(agent_status_path(inp["session_id"], StateOptions(data_dir=str(dp)))).read())
            a.pop("updatedAt"), b.pop("updatedAt")
            assert a == b


def test_record_agent_status_failure_log_matches_v9(tmp_path):
    lines = []
    for who in ("v9", "py"):
        d = tmp_path / who
        d.mkdir()
        (d / "status").write_text("x")
        if who == "v9":
            v9("agent-status", "recordAgentStatus", {"session_id": "s"}, "idle", {"dataDir": str(d)})
        else:
            record_agent_status({"session_id": "s"}, "idle", StateOptions(data_dir=str(d)))
        lines.append(re.sub(r"^\S+ ", "", (d / "logs" / "hooks.log").read_text()).replace(str(d), "D"))
    assert lines[0] == lines[1] == "agent status (idle): unsafe status dir: D/status\n"
