"""render_stats on subagent records whose timestamps are not numbers (hand-edited state): fixed output."""
import pytest
from odd_claude.lib import stats as st

HEAD = "odd-claude stats (this session, local data only)\nNo transcript to read for this session yet.\nsubagents  "


@pytest.mark.parametrize("subs,tail", [
    ([{"id": "a", "type": "t", "startedAt": None, "endedAt": 5}], "1 subagent (0 running) · 0s finished work"),
    ([{"id": "a", "type": "t", "startedAt": 0, "endedAt": None}], "1 subagent (0 running) · 0s finished work"),
    ([{"id": "b", "type": "t", "startedAt": "100", "endedAt": 5000}], "1 subagent (0 running) · 4s finished work"),
    ([{"id": "c", "type": "t", "startedAt": True, "endedAt": 2000}], "1 subagent (0 running) · 1s finished work"),
    ([{"id": "d", "type": "t", "startedAt": "x", "endedAt": 5000}], "1 subagent (0 running) · NaNs finished work"),
    ([{"id": "e", "type": "t", "startedAt": "", "endedAt": "61000"}, {"id": "z", "type": "t", "startedAt": 0, "endedAt": 1000}], "2 subagents (0 running) · 1m02s finished work"),
])
def test_render_stats_coerces_like_js(subs, tail):
    assert st.render_stats(st.StatsView(None, subs, None, None)) == HEAD + tail
