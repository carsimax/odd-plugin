"""Differential: StopFailure classification, log line and advisory arming (read back through the next UserPromptSubmit) against v9."""
import json

import pytest

from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9

CASES = [
    {"session_id": "s1", "error": "billing_error"},
    {"session_id": "s1", "error": "overloaded"},
    {"session_id": "s1", "error": "mystery", "error_details": "429 Too Many Requests"},
    {"session_id": "s1", "error": "mystery", "error_details": "HTTP 503 service unavailable"},
    {"session_id": "s1", "error": "authentication_failed"},
    {"session_id": "s1", "error": "invalid_request"},
    {"session_id": "s1", "error": "rate_limit"},
    {"session_id": "s1"},
    {"session_id": "s1", "error": 5, "error_details": {}},
    {"error": "rate_limit"},
    {"session_id": "", "error": "rate_limit"},
    {"session_id": "s1", "error": "timeout"},
    {"session_id": "s1", "error": "unknown", "error_details": "network socket hang up ECONNRESET"},
]


@pytest.mark.parametrize("n", range(len(CASES)))
def test_stop_failure_matches_v9(tmp_path, n):
    d = Duo(tmp_path)
    assert d.run("StopFailure", CASES[n]) == (0, "")
    d.run("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"})
    d.run("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"})
    d.same_tree(f"case {n}")
