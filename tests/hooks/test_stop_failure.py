"""Port of v9 hooks/stop-failure.spec.ts (7 `test(` calls)."""
import json
import re

from hooks.hookkit import SILENT, hook, log_text, pair


def fail(inp, data, raw=None):
    return hook("StopFailure", inp, data, raw=raw)


def prompt(data, sid="s1"):
    return json.loads(hook("UserPromptSubmit", {"session_id": sid, "prompt": "sigue"}, data).stdout)["hookSpecificOutput"]["additionalContext"]


def test_exhausted_category_billing_error_arms_a_30_min_advisory_logged_and_silent(tmp_path):
    assert pair(fail({"session_id": "s1", "error": "billing_error"}, tmp_path)) == SILENT
    assert "StopFailure: quota (billing_error)" in log_text(tmp_path)
    p = prompt(tmp_path)
    assert "quota failure; avoid that model for about 30 min" in p
    assert "/model" in p
    assert "Anthropic models only" in p


def test_transient_category_overloaded_arms_a_2_min_advisory(tmp_path):
    fail({"session_id": "s1", "error": "overloaded"}, tmp_path)
    assert "StopFailure: provider_unavailable (overloaded)" in log_text(tmp_path)
    assert "provider_unavailable failure; avoid that model for about 2 min" in prompt(tmp_path)


def test_classifies_from_error_details_when_the_error_type_is_unknown(tmp_path):
    fail({"session_id": "s1", "error": "mystery", "error_details": "429 Too Many Requests"}, tmp_path)
    assert "StopFailure: rate_limit (mystery)" in log_text(tmp_path)
    assert "rate_limit failure" in prompt(tmp_path)


def test_advice_is_scoped_to_the_failing_session(tmp_path):
    fail({"session_id": "s1", "error": "rate_limit"}, tmp_path)
    assert "fallback-model" not in prompt(tmp_path, "s2")
    assert "fallback-model" in prompt(tmp_path, "s1")


def test_without_a_session_id_logs_the_classification_arms_nothing_and_stays_silent(tmp_path):
    assert pair(fail({"error": "rate_limit"}, tmp_path)) == SILENT
    assert pair(fail({"session_id": "", "error": "rate_limit"}, tmp_path)) == SILENT
    assert len(re.findall(r"StopFailure: rate_limit \(rate_limit\)", log_text(tmp_path))) == 2
    assert not (tmp_path / "status").exists()
    assert "fallback-model" not in prompt(tmp_path)


def test_empty_or_non_string_fields_log_other_unknown_and_arm_nothing(tmp_path):
    assert pair(fail({"session_id": "s1"}, tmp_path)) == SILENT
    assert pair(fail({"session_id": "s1", "error": 5, "error_details": {}}, tmp_path)) == SILENT
    assert len(re.findall(r"StopFailure: other \(unknown\)", log_text(tmp_path))) == 2
    assert "fallback-model" not in prompt(tmp_path)


def test_empty_or_malformed_stdin_exits_0_with_no_output(tmp_path):
    assert pair(fail(None, tmp_path, raw="")) == SILENT
    assert pair(fail(None, tmp_path, raw="{not json")) == SILENT
