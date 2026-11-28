"""Contract fixture test: the agent-status fixture loads, and a fresh Python write reproduces it byte-identical once its two
volatile values (<SANDBOX> cwd, <TIMESTAMP> updatedAt) are placed."""
import json
import os

from odd_claude.lib.agent_status import agent_status_path, write_agent_status
from odd_claude.lib.js import js_stringify
from odd_claude.lib.state import StateOptions

from .conftest import fixture_text


def test_fixture_loads_and_has_the_documented_shape():
    j = json.loads(fixture_text("agent-status/agent-status.json"))
    assert list(j) == ["schema", "session", "cwd", "state", "updatedAt"]
    assert j["schema"] == "odd-claude.agent-status/v1" and j["state"] in ("idle", "working", "ended")


def test_write_reproduces_the_fixture_byte_identical(tmp_path):
    raw = fixture_text("agent-status/agent-status.json")
    j = json.loads(raw)
    assert js_stringify(j, 2) + "\n" == raw
    o = StateOptions(data_dir=str(tmp_path / "data"))
    write_agent_status(j["session"], j["state"], str(tmp_path / "work"), o)
    p = agent_status_path(j["session"], o)
    assert os.stat(p).st_mode & 0o777 == 0o600
    written = json.loads(open(p).read())
    written["cwd"] = written["cwd"].replace(str(tmp_path), "<SANDBOX>")
    written["updatedAt"] = "<TIMESTAMP>"
    assert js_stringify(written, 2) + "\n" == raw
