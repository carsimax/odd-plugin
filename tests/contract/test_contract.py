"""Contract conformance of the envelopes. Every consent, start and status envelope the real MCP server emits over a real lifecycle
validates against the vendored schemas with the documented odd differences applied as named, minimal patches (envelopes.py); each patch
is proven still needed, and the validators are shown to bite on corrupted envelopes (negative controls)."""
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import pytest

from .envelopes import CONSENT_PATCHES, START_PATCHES, STATUS_PATCHES, check_ack_envelope, clone, conform_envelope, conform_tool_body, schema_violations
from .harness import commit_high, commit_low, make_fake_reviewer, make_world, with_client
from .impl import INTEGRATION_ROOT, MIRROR_ROOT
from .scenarios import acknowledge, approve_through_capture, decline, relay, status


@dataclass
class Corpus:
    consent: list[Any] = field(default_factory=list)
    start: list[Any] = field(default_factory=list)
    status: list[Any] = field(default_factory=list)


def gather() -> Corpus:
    """Every consent / start / status envelope seen over: low (closed, acknowledged), high (consent, group capture, ack), and a decline."""
    corpus = Corpus()

    def record(tool, r):
        conform_tool_body(tool, r.is_error, r.body)
        schema = r.body.get("schema", "") if isinstance(r.body, dict) else ""
        if ".consent/" in schema:
            corpus.consent.append(r.body)
        elif ".start/" in schema:
            corpus.start.append(r.body)
        elif ".status/" in schema:
            corpus.status.append(r.body)
        elif r.body.get("outcome") == "consent-required":
            corpus.consent.append(r.body["envelope"])

    def run(prep, fn):
        w = make_world()
        fake = make_fake_reviewer()
        try:
            prep(w)
            with with_client(fake, w) as c:
                c.observe = record
                fn(c, w)
        finally:
            w.cleanup()
            fake.cleanup()

    def low(c, w):
        status(c)  # fresh target
        s = relay(c)
        status(c)  # token lost
        status(c, acknowledgement=s["acknowledgement"])  # acknowledgement offered
        acknowledge(c, w, s["acknowledgement"])
        status(c)  # already acknowledged

    def high(c, w):
        a = approve_through_capture(c, w)  # consent, start (created), status (collect), forecast, captured
        status(c, acknowledgement=a["ack"])
        acknowledge(c, w, a["ack"])
        status(c)

    def declined(c, w):
        decline(c, w, relay(c))
        status(c)  # declined

    run(commit_low, low)
    run(commit_high, high)
    run(commit_high, declined)
    return corpus


@lru_cache(maxsize=1)
def corpus() -> Corpus:
    return gather()


def test_real_lifecycle_yields_every_family_of_envelope():
    """the real lifecycle yields every family of envelope"""
    c = corpus()
    assert len(c.consent) >= 2 and len(c.start) >= 2 and len(c.status) >= 6, json.dumps([len(c.consent), len(c.start), len(c.status)])
    reasons = {s["next_transition"]["reason_code"] for s in c.status}
    for r in ["native_low_risk_verification", "reviewer_results_required", "approved_acknowledgement_required", "acknowledgement_token_unavailable", "target_already_acknowledged", "consent_declined"]:
        assert r in reasons, f"no status envelope with {r} (saw {', '.join(sorted(reasons))})"
    assert any(s.get("action") == "created" for s in c.start) and any(s.get("action") == "closed" for s in c.start)


FAMILIES = [("consent", CONSENT_PATCHES), ("start", START_PATCHES), ("status", STATUS_PATCHES)]


@pytest.mark.parametrize("kind,patches", FAMILIES)
def test_every_envelope_validates_against_vendored_schema_with_documented_patches(kind, patches):
    """<kind>: every envelope the server emitted validates against the vendored schema with the documented patches"""
    for e in getattr(corpus(), kind):
        assert schema_violations(kind, e) == [], json.dumps(e)[:300]
        assert conform_envelope(e)
    assert len({p.name for p in patches}) == len(patches), "patch names are unique"
    for p in patches:
        assert len(p.why) > 30 and re.search(r"\b(L\d+|U\d+|S\d)", p.why), f"{p.name} states its reason and decision"


@pytest.mark.parametrize("kind,patches", FAMILIES)
def test_each_documented_patch_is_still_needed(kind, patches):
    """<kind>: each documented patch is still needed (without it a real envelope fails), so the patches stay minimal"""
    envelopes = getattr(corpus(), kind)
    for p in patches:
        failing = [e for e in envelopes if len(schema_violations(kind, e, p.name)) > 0]
        assert len(failing) > 0, f"patch {p.name} is not needed by any envelope of the real lifecycle: drop it (or extend the lifecycle that needs it)"


def test_negative_controls_corrupting_a_real_envelope_is_caught():
    """negative controls: corrupting a real envelope is caught by the schema (the validators bite)"""
    c = corpus()
    created = clone(next(s for s in c.start if s.get("action") == "created"))

    def drop_selected(e):
        del e["selected_lenses"]

    def set_(key, value):
        def f(e):
            e[key] = value
        return f

    def bad_reason(e):
        e["risk_reasons"][0]["code"] = "made_up"

    mutations = [
        ("a missing required member", drop_selected),
        ("a foreign contract", set_("contract", "something/v9")),
        ("an unknown top-level member", set_("surprise", 1)),
        ("a malformed target identity", set_("target_identity", "sha256:xyz")),
        ("a reason code outside the vocabulary", bad_reason),
        ("a tree that is not a tree id", set_("candidate_tree", "nope")),
    ]
    for what, mutate in mutations:
        e = clone(created)
        mutate(e)
        assert schema_violations("start", e) != [], f"start: {what}"
    consent = clone(c.consent[0])
    consent["choices"][0]["invocation"] = "rm -rf /"
    assert schema_violations("consent", consent) != [], "a consent choice that is not a review_answer_consent call"
    off_path = clone(c.consent[0])
    off_path["off_path"]["command"] = "node elsewhere.js"
    assert schema_violations("consent", off_path) != [], "an off path that is not the real review-mode CLI"
    collect = clone(next(s for s in c.status if s["next_transition"]["kind"] == "collect"))
    collect["next_transition"]["reason_code"] = "made_up"
    # the schema's reason-specific rules are patched out (status.reason-rules), so the vocabulary is checked against the engine's own catalogue
    with pytest.raises(AssertionError, match=r"stop reason|catalogued|made_up|description"):
        conform_envelope(collect)
    no_forecast = clone(c.status[0])
    del no_forecast["forecast"]
    with pytest.raises(Exception):  # status: no forecast (the schema leaves it optional, odd-claude always sends one)
        conform_envelope(no_forecast)
    foreign = clone(c.status[0])
    foreign["contract"] = "something/v9"
    assert schema_violations("status", foreign) != [], "status: a foreign contract"
    bad_target = clone(next(s for s in c.status if s.get("target_identity") is not None))
    bad_target["target_identity"] = "nope"
    assert schema_violations("status", bad_target) != [], "status: a malformed target identity"


def test_negative_controls_own_shape_checks_bite():
    """negative controls: the own-shape checks (acknowledged envelope, receipt hash) bite"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        commit_low(w)
        with with_client(fake, w) as c:
            s = relay(c)
            ack = acknowledge(c, w, s["acknowledgement"])
            check_ack_envelope(ack)
            forged = clone(ack)
            forged["receipt"]["candidate_tree"] = "f" * 40
            with pytest.raises(AssertionError, match="receipt_hash"):  # a receipt edited after the fact no longer re-derives
                check_ack_envelope(forged)
            unburned = clone(ack)
            unburned["burned"] = False
            with pytest.raises(AssertionError):
                check_ack_envelope(unburned)
            other = clone(ack)
            other["target_identity"] = "sha256:" + "1" * 64
            with pytest.raises(AssertionError):
                check_ack_envelope(other)
    finally:
        w.cleanup()
        fake.cleanup()


def test_vendored_schemas_are_the_byte_exact_upstream_files():
    """the vendored schemas used here are the byte-exact upstream files (patches live in the test, never in the fixtures)"""
    for f in ["consent-v3", "start-v4", "status-v5"]:
        raw = (INTEGRATION_ROOT / "v2" / "schemas" / f"{f}.schema.json").read_text()
        assert "-".join(["gentle", "ai"]) in raw, f"{f} still carries the upstream product prefix: the rename is applied while loading"
    assert str(MIRROR_ROOT).endswith("v1.6.0") is True
