"""The lifecycle steps of a review as a MCP client takes them, shared by the conformance tests. Every step goes through the real stdio
server, follows only what the previous envelope told the client to do (consent choices, status transitions, forecasts) and returns the
raw bodies so a test can assert on them."""
import json
import os
from typing import Any

from .harness import RANGE, McpClient, World, consent_args, error_code, git, good, lit, write

Ack = dict[str, str]  # {lineage_id, target_identity, expected_revision, token}


def relay(c: McpClient, **extra: Any) -> Any:
    """review_start on the committed range: the consent envelope for medium/high, the closed start for low."""
    return good(c.call("review_start", {**RANGE, **extra}))


def grant(c: McpClient, w: World, consent: Any) -> Any:
    """The human's `granted` answer to a consent envelope, exactly as its choice invocation spells it."""
    return good(c.call("review_answer_consent", {"cwd": w.repo, **RANGE, **consent_args(consent, "granted")}))


def decline(c: McpClient, w: World, consent: Any) -> Any:
    return good(c.call("review_answer_consent", {"cwd": w.repo, **RANGE, **consent_args(consent, "declined")}))


def status(c: McpClient, **extra: Any) -> Any:
    return good(c.call("review_status", {**RANGE, **extra}))


def take_collect(c: McpClient, transition: Any) -> tuple[Any, Any]:
    """Takes the `collect` transition status offers: the first call returns the forecast (nothing ran), the second acknowledges exactly
    that forecast. Returns (forecast, captured)."""
    assert transition["kind"] == "collect", json.dumps(transition)[:300]
    args = lit(transition["collect"]["arguments"])
    forecast = good(c.call(transition["collect"]["command"], args))
    assert forecast["outcome"] == "forecast"
    captured = good(c.call(transition["collect"]["command"], {**args, "reviewer_run_acknowledged": True, "reviewer_run_binding": forecast["reviewer_run_binding"]}))
    return forecast, captured


def acknowledge(c: McpClient, w: World, ack: Ack) -> Any:
    return good(c.call("review_acknowledge_approved", {"cwd": w.repo, **ack}))


def run_to_outcome(c: McpClient, **args: Any) -> Any:
    """review_run until it stops asking for the forecast acknowledgement (at most 6 rounds); returns the first other outcome."""
    for _ in range(6):
        r = good(c.call("review_run", {**RANGE, **args}))
        if r["outcome"] != "forecast":
            return r
        again = good(c.call("review_run", {**RANGE, **args, "reviewer_run_acknowledged": True, "reviewer_run_binding": r["reviewer_run_binding"]}))
        if again["outcome"] != "forecast":
            return again
    raise RuntimeError("review_run kept forecasting")


def correct_and_commit(w: World, text: str = "ONE\ntwo\nthree\n") -> None:
    """Edits a.txt as the correction of a CRITICAL finding on it and commits (the corrected range is the new candidate)."""
    write(os.path.join(w.repo, "a.txt"), text)
    git(w.repo, "commit", "-q", "-am", "fix the finding")


def approve_through_capture(c: McpClient, w: World) -> dict[str, Any]:
    """consent -> granted -> collect -> capture -> approved; returns everything a later step needs."""
    consent = relay(c)
    assert consent["action"] == "consent_required"
    started = grant(c, w, consent)
    st = status(c)
    _, captured = take_collect(c, st["next_transition"])
    assert captured["outcome"] == "captured"
    assert captured["capture"]["state"] == "approved"
    return {"consent": consent, "started": started, "collect": st["next_transition"], "captured": captured, "ack": captured["capture"]["acknowledgement"]}


__all__ = ["error_code"]
