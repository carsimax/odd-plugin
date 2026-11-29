"""The review lifecycle end to end over the REAL stdio MCP server (the review server entry resolved by impl.py, as a child process) with a
FAKE `claude` first on its PATH (the real binary is never run), and the delivery gate / Stop reminder of every final state with RDD on
and off. The risk tiers come from the real classifier: a dependency change is high (4 lenses), a deletion medium (1 lens), documentation
low (0). Every tool result the server returns is checked by the envelope conformance (envelopes.py) as it goes by."""
import json
import os
import re
from contextlib import contextmanager

from .envelopes import conform_tool_body
from .harness import (
    RANGE, REVIEW_TOOL_NAMES, SEVERE, UNREVIEWED_DELIVERY_NOTICE, World, commit_high, commit_low, commit_medium, error_code, good, lineage_dirs,
    make_fake_reviewer, make_world, run_hook, set_review_mode, with_client,
)
from .impl import entry
from .scenarios import acknowledge, approve_through_capture, correct_and_commit, decline, grant, relay, run_to_outcome, status, take_collect
from .store import is_target_consumed, list_lineages, read_state

seen: set[str] = set()
tools_used: set[str] = set()


@contextmanager
def scenario(prep, findings=None):
    w = make_world()
    fake = make_fake_reviewer(findings=findings)
    try:
        prep(w)
        with with_client(fake, w) as c:
            def observe(tool, r):
                tools_used.add(tool)
                seen.add(conform_tool_body(tool, r.is_error, r.body))

            c.observe = observe
            yield c, w, fake
    finally:
        w.cleanup()
        fake.cleanup()


# ---- the delivery notice and the Stop reminder, as Claude Code would invoke them ----


def on(w: World) -> None:
    set_review_mode("enable", w)


def off(w: World) -> None:
    set_review_mode("disable", w)


SILENT = (0, "")


def allow_push(w: World) -> None:
    """The delivery gate without the S6b ask: a global guardrails config (HOME is the world dir) that allows `git push`."""
    d = os.path.join(w.dir, ".odd-claude")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "runtime-guardrails.json"), "w") as f:
        json.dump({"guardedCommands": {"gitPush": "allow"}}, f)


def gate(w: World, command: str = "git push", guarded: bool = False):
    if not guarded:
        allow_push(w)
    return run_hook("PreToolUse", {"session_id": "s1", "cwd": w.repo, "tool_name": "Bash", "tool_input": {"command": command}}, w)


def stop(w: World, session: str = "s1"):
    return run_hook("Stop", {"session_id": session, "cwd": w.repo, "stop_hook_active": False}, w)


def noticed(r, why: str) -> None:
    """The delivery hook never denies: an unreviewed candidate yields the one advisory notice and nothing else."""
    assert r[0] == 0, why
    assert json.loads(r[1]) == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": UNREVIEWED_DELIVERY_NOTICE}}, why
    assert not re.search(r'permission|"decision"', r[1], re.I), why


def allowed(r, why: str) -> None:
    """Nothing is shown (the command just runs)."""
    assert r == SILENT, why


def consumed(w: World, target: str) -> str:
    return is_target_consumed(w.common_dir, target)


def pair(o, *keys):
    return [o[k] for k in keys]


# ---------------------------------------------------------------------------------------------


def test_low_risk_zero_lenses():
    """low risk (0 lenses): approved at once, acknowledged once, consumed; no reviewer ever runs"""
    with scenario(commit_low) as (c, w, fake):
        on(w)
        allowed(gate(w), "a low-risk range is not due: nothing to review")
        s = relay(c)
        assert pair(s, "action", "state", "risk_level", "lenses_required", "selected_lenses") == ["closed", "approved", "low", False, []]
        assert consumed(w, s["target_identity"]) == "not_consumed", "approved is not consumed until acknowledged"

        # a client that lost the token can only stop
        lost = status(c)
        assert pair(lost["next_transition"], "kind", "reason_code") == ["stop", "acknowledgement_token_unavailable"]
        offered = status(c, acknowledgement=s["acknowledgement"])
        assert pair(offered["next_transition"], "kind", "reason_code") == ["execute", "approved_acknowledgement_required"]

        ack = acknowledge(c, w, s["acknowledgement"])
        assert ack["receipt"]["risk_level"] == "low"
        assert ack["receipt"]["selected_lenses"] == []
        assert consumed(w, s["target_identity"]) == "consumed"
        done = status(c)
        assert pair(done["next_transition"], "kind", "reason_code") == ["stop", "target_already_acknowledged"]
        # a second acknowledgement of the burned lineage is refused and burns nothing
        assert error_code(c.call("review_acknowledge_approved", {"cwd": w.repo, **s["acknowledgement"]})) == "target_already_acknowledged"
        assert len(lineage_dirs(w.common_dir)) == 1
        assert len(fake.calls()) == 0, "low risk spawns no reviewer"
        allowed(gate(w), "consumed")
        off(w)
        allowed(gate(w), "RDD off")


def test_medium_risk_one_lens():
    """medium risk (1 lens): consent, capture of the single slot, acknowledge; the notice does not need it"""
    with scenario(commit_medium) as (c, w, fake):
        on(w)
        consent = relay(c)
        assert pair(consent, "action", "risk_level") == ["consent_required", "medium"]
        assert len(lineage_dirs(w.common_dir)) == 0, "relaying consent creates no authority"
        started = grant(c, w, consent)
        assert [started["action"], started["state"], len(started["selected_lenses"])] == ["created", "reviewing", 1]

        st = status(c)
        assert st["next_transition"]["collect"]["command"] == "review_capture", "a single slot is admitted by review_capture"
        assert len(st["next_transition"]["collect"]["inputs"]) == 1
        forecast, captured = take_collect(c, st["next_transition"])
        assert len(forecast["reviewers"]) == 1
        assert len(fake.calls()) == 1, "only the acknowledged call ran a reviewer (the forecast ran none)"
        assert captured["capture"]["state"] == "approved"
        assert consumed(w, consent["target_identity"]) == "not_consumed"
        allowed(gate(w), "medium risk is not due for delivery review")

        ack = acknowledge(c, w, captured["capture"]["acknowledgement"])
        assert ack["receipt"]["risk_level"] == "medium"
        assert consumed(w, consent["target_identity"]) == "consumed"
        assert read_state(w.common_dir, started["lineage_id"])["burned"] is True
        allowed(gate(w), "consumed")


def test_high_risk_four_lenses():
    """high risk (4 lenses): group capture; the notice shows until the review is acknowledged, then not; a new commit is a new candidate"""
    with scenario(commit_high) as (c, w, fake):
        # a recorded RDD off wins over the default (on): silent whatever the review state is
        off(w)
        allowed(gate(w), "RDD off, unreviewed high risk")
        allowed(stop(w), "RDD off: no Stop reminder")
        on(w)
        noticed(gate(w), "unreviewed high risk")
        assert gate(w, "git status")[1] == "", "only deliveries show the notice"
        reminder = stop(w)
        assert reminder[0] == 0
        block = json.loads(reminder[1])
        assert sorted(block.keys()) == ["decision", "reason"]
        assert block["decision"] == "block"
        for t in re.findall(r"\breview_[a-z_]+\b", block["reason"].replace("mcp__odd-review__", "")):
            assert t in REVIEW_TOOL_NAMES, f"the Stop reason names {t}"
        allowed(stop(w), "the Stop reminder fires once per session and candidate")

        a = approve_through_capture(c, w)
        consent, started, collect, captured, ack = a["consent"], a["started"], a["collect"], a["captured"], a["ack"]
        assert len(started["selected_lenses"]) == 4
        assert collect["collect"]["command"] == "review_capture_group"
        assert len(collect["collect"]["inputs"]) == 4
        assert sorted(x["lens"] for x in fake.calls()) == ["readability", "reliability", "resilience", "risk"]
        assert all(x["role"] == "lens" and "--tools" in x["args"] and "--bare" not in x["args"] for x in fake.calls()), "isolated reviewer arguments"
        assert len(captured["capture"]["pending_lenses"]) == 0
        assert not re.search(r"permission", gate(w)[1]), "approved but not yet acknowledged never denies"

        acknowledge(c, w, ack)
        assert consumed(w, consent["target_identity"]) == "consumed"
        allowed(gate(w), "acknowledged")
        allowed(gate(w, "gh pr create --fill"), "acknowledged, gh pr create")
        allowed(stop(w, "s2"), "consumed: nothing to remind")

        commit_high(w, "9.9.9")
        noticed(gate(w), "a new commit is a new candidate")
        off(w)
        allowed(gate(w), "RDD off again")
        assert len(lineage_dirs(w.common_dir)) == 1


def test_correction_severe_finding():
    """correction: a severe finding asks for a fix; the validator approves the CORRECTED identity; the original is never consumed"""
    with scenario(commit_high, {"risk": [SEVERE]}) as (c, w, fake):
        on(w)
        consent = relay(c)
        started = grant(c, w, consent)
        original = started["target_identity"]
        asked = run_to_outcome(c, lineage_id=started["lineage_id"])
        assert asked["outcome"] == "input-required"
        assert asked["correction"]["allowed_paths"] == ["a.txt"]
        assert asked["correction"]["attempts_remaining"] == 1
        assert read_state(w.common_dir, started["lineage_id"])["state"] == "correction_required"
        assert not re.search(r"permission", gate(w)[1]), "a severe finding never denies a delivery"

        # a second START of the same candidate while the correction is pending must not open another lineage
        assert error_code(c.call("review_start", dict(RANGE))) == "correction_lineage_pending"
        assert len(lineage_dirs(w.common_dir)) == 1

        correct_and_commit(w)
        assert not re.search(r"permission", gate(w)[1]), "corrected but not yet validated never denies"
        closed = run_to_outcome(c, lineage_id=started["lineage_id"])
        assert closed["outcome"] == "closed"
        assert closed["target_identity"] != original
        assert closed["acknowledgement"]["target_identity"] == closed["target_identity"]
        assert len([x for x in fake.calls() if x["role"] == "validator"]) == 1
        assert consumed(w, closed["target_identity"]) == "consumed"
        assert consumed(w, original) == "not_consumed"
        allowed(gate(w), "the corrected range is the approved identity")
        assert len(lineage_dirs(w.common_dir)) == 1
        lineage = read_state(w.common_dir, started["lineage_id"])
        assert lineage["target_identity"] == closed["target_identity"]
        assert lineage["burned"] is True
        # the history is unchanged: going back to the reviewed (uncorrected) range is not consumed
        after = status(c)
        assert pair(after["next_transition"], "kind", "reason_code") == ["stop", "target_already_acknowledged"]


def test_decline_silences_notice_next_candidate_asks_again():
    """decline: the explicit decline of that exact candidate silences the notice; the next candidate asks again"""
    with scenario(commit_high) as (c, w, fake):
        on(w)
        noticed(gate(w), "unreviewed")
        consent = relay(c)
        out = decline(c, w, consent)
        assert pair(out, "outcome", "reason_code", "risk_level") == ["declined", "consent_declined", "high"]
        assert len(lineage_dirs(w.common_dir)) == 0, "a decline creates no lineage"
        st = status(c)
        assert pair(st["next_transition"], "kind", "reason_code") == ["stop", "consent_declined"]
        assert consumed(w, consent["target_identity"]) == "not_consumed"
        allowed(gate(w), "declined")
        allowed(stop(w), "declined: no reminder")

        commit_high(w, "5.5.5")
        noticed(gate(w), "a new candidate is not covered by the old decline")
        again = relay(c)
        assert again["action"] == "consent_required"
        assert again["target_identity"] != consent["target_identity"]
        off(w)
        allowed(gate(w), "RDD off")


def test_consent_is_the_humans():
    """consent is the human's: relaying twice, a wrong binding or a moved candidate never grants anything"""
    with scenario(commit_high) as (c, w, fake):
        consent = relay(c)
        again = relay(c)
        assert again == consent, "the consent envelope is stable"
        # a granted answer whose binding belongs to another candidate is refused and records nothing
        bad = c.call("review_answer_consent", {"cwd": w.repo, **RANGE, "target_identity": consent["target_identity"], "consent": "granted", "consent_binding": "sha256:" + "0" * 64})
        assert error_code(bad) == "binding_drift"
        assert len(lineage_dirs(w.common_dir)) == 0
        # review_run only relays consent; it never answers it
        r = good(c.call("review_run", dict(RANGE)))
        assert r["outcome"] == "consent-required"
        assert len(lineage_dirs(w.common_dir)) == 0
        assert list_lineages(w.common_dir) == []


def test_coverage_every_tool_and_envelope_family_exercised():
    """coverage: every tool of the server and every envelope family was exercised and conformed"""
    entry("review-server")  # aggregates what the tests above saw: with no server entry it fails on the missing entry, not on an empty tally
    assert sorted(tools_used) == ["review_acknowledge_approved", "review_answer_consent", "review_capture", "review_capture_group", "review_run", "review_start", "review_status"]
    for k in ["consent", "start", "start-outcome", "status", "ack", "run:captured", "run:forecast", "run:closed", "run:input-required", "run:consent-required", "error"]:
        assert k in seen, f"no {k} envelope was conformance-checked (saw {', '.join(sorted(seen))})"
    assert len(REVIEW_TOOL_NAMES) >= 10


def test_git_push_asks_with_the_delivery_notice_without_the_allow_config():
    """without the guardrails config, `git push` asks (S6b) and the unreviewed-candidate notice rides along"""
    with scenario(commit_high) as (c, w, fake):
        on(w)
        code, out = gate(w, guarded=True)
        assert code == 0
        o = json.loads(out)["hookSpecificOutput"]
        assert o["permissionDecision"] == "ask"
        assert o["additionalContext"] == UNREVIEWED_DELIVERY_NOTICE
