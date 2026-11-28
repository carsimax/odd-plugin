"""Ported from v9 lib/agent-status.spec.ts, plus record_agent_status."""
import json
import os
from datetime import datetime

import pytest

from odd_claude.lib.agent_status import agent_status_path, record_agent_status, write_agent_status
from odd_claude.lib.state import StateOptions


def test_writes_status_file_atomically_with_state_cwd_and_updated_at(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    write_agent_status("s1", "working", "/work/p", o)
    p = agent_status_path("s1", o)
    assert p == str(tmp_path / "status" / "s1.json")
    j = json.loads(open(p).read())
    assert (j["state"], j["cwd"], j["session"], j["schema"]) == ("working", "/work/p", "s1", "odd-claude.agent-status/v1")
    datetime.fromisoformat(j["updatedAt"].replace("Z", "+00:00"))
    assert os.stat(p).st_mode & 0o077 == 0
    assert open(p).read().endswith("}\n")
    write_agent_status("s1", "idle", None, o)
    assert json.loads(open(p).read())["state"] == "idle" and json.loads(open(p).read())["cwd"] is None
    assert os.listdir(tmp_path / "status") == ["s1.json"]


def test_a_symlinked_status_dir_is_refused_and_nothing_is_written_through_it(tmp_path):
    data, out = tmp_path / "d", tmp_path / "out"
    data.mkdir()
    out.mkdir()
    os.symlink(out, data / "status")
    with pytest.raises(OSError):
        write_agent_status("s", "idle", "/c", StateOptions(data_dir=str(data)))
    assert os.listdir(out) == []


def test_record_agent_status_needs_a_session_id_and_never_raises(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    for bad in [{}, {"session_id": ""}, {"session_id": 5}]:
        record_agent_status(bad, "idle", o)
    assert not (tmp_path / "status").exists()
    record_agent_status({"session_id": "s", "cwd": 7}, "ended", o)
    assert json.loads((tmp_path / "status" / "s.json").read_text())["cwd"] is None
    (tmp_path / "status" / "s.json").unlink()
    (tmp_path / "status").rmdir()
    (tmp_path / "status").write_text("x")  # not a directory: the write fails and is logged
    record_agent_status({"session_id": "s"}, "idle", o)
    assert "agent status (idle): unsafe status dir" in (tmp_path / "logs" / "hooks.log").read_text()
