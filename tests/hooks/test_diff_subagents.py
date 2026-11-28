"""Differential: SubagentStart / SubagentStop recording against v9 (always silent; the session state written must match)."""
import json

from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9


def test_start_stop_sequences_write_the_same_state(tmp_path):
    d = Duo(tmp_path)
    steps = [
        ("SubagentStart", {"session_id": "s1", "agent_id": "a1", "agent_type": "odd-worker"}),
        ("SubagentStart", {"session_id": "s1", "agent_id": "a2", "agent_type": "odd-explore"}),
        ("SubagentStart", {"session_id": "s1", "agent_id": "a1", "agent_type": "odd-claude:odd-worker"}),
        ("SubagentStop", {"session_id": "s1", "agent_id": "a1"}),
        ("SubagentStop", {"session_id": "s1", "agent_id": "ghost"}),
        ("SubagentStart", {"session_id": "s1", "agent_id": "a3"}),
        ("SubagentStart", {"session_id": "s1", "agent_id": "", "agent_type": "x"}),
        ("SubagentStart", {"agent_id": "a9"}),
        ("SubagentStop", {"session_id": "s1"}),
        ("SubagentStart", {"session_id": "s2", "agent_id": 7, "agent_type": "odd-worker"}),
        ("SubagentStart", {"session_id": "s2", "agent_id": "b1", "agent_type": 5}),
    ]
    for event, inp in steps:
        assert d.run(event, inp) == (0, ""), (event, inp)
    d.same_tree("subagent records")


def test_the_cap_of_50_records_matches_v9(tmp_path):
    d = Duo(tmp_path)
    for n in range(55):
        d.run("SubagentStart", {"session_id": "s1", "agent_id": f"a{n}", "agent_type": "odd-worker"})
    d.same_tree("50 records")
