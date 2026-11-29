"""Structural conformance of every envelope the review engine and the MCP server emit, against the vendored upstream schemas under
<repo>/test-fixtures/review/vendor (byte-exact, never edited). The schemas describe the upstream product, so odd-claude's documented
differences are applied here as EXPLICIT, NAMED, MINIMAL patches (`SchemaPatch`), each with the reason and the log entry that decided
it. `test_contract.py` proves each patch is still needed (dropping any one makes a real envelope fail), so the list cannot grow stale or
silently widen."""
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from .impl import INTEGRATION_ROOT
from .schema import validate
from .store import validate_receipt

# The contract strings and catalogue of the envelopes, frozen here so no product module is imported.
REVIEW_CONTRACT = "odd-claude.review-integration/v2"
CONSENT_SCHEMA = "odd-claude.review-integration.consent/v3"
START_SCHEMA = "odd-claude.review-integration.start/v4"
CAPTURE_SCHEMA = "odd-claude.review-integration.capture/v1"
ACK_SCHEMA = "odd-claude.review-integration.review-acknowledged/v1"
OUTCOME_SCHEMA = "odd-claude.review-integration.start-outcome/v1"
REASON_DESCRIPTIONS: dict[str, str] = {
    "not_due": "The candidate has no changes, so no review is due",
    "escalated": "The review was escalated and needs a human decision",
    "target_already_acknowledged": "This candidate was already reviewed and acknowledged",
    "correction_budget_exhausted": "The correction attempts are already used",
    "role_capacity_exceeded": "The admitted role results are full",
    "manual_intervention_required": "Manual intervention is required to proceed",
    "invalidated": "The review authority was invalidated; change the candidate and start again",
    "consent_declined": "Review was declined for this candidate; a different candidate asks again",
    "acknowledgement_token_unavailable": "The approval is pending but its one-shot acknowledgement token was not supplied",
    "corrupted_or_unverifiable_authority": "Review authority is corrupted or unverifiable",
    "fresh_target_ready": "Target is unreviewed and ready for initial review start",
    "native_low_risk_verification": "Low risk candidate eligible for native verification",
    "reviewer_results_required": "Reviewer lens artifacts required for current revision",
    "refuter_results_available": "Blocking findings can be challenged by an optional refuter before correction",
    "review_completion_required": "Every lens result is admitted; the review must be settled",
    "correction_required": "A correction of the blocking findings is required",
    "validator_result_required": "A validator result is required for the corrected candidate",
    "approved_acknowledgement_required": "Approved review awaits its one-shot acknowledgement",
}
# the real off switch of this installation
OFF_PATH_COMMAND = "odd-claude review-mode disable"


def clone(value: Any) -> Any:
    return json.loads(json.dumps(value))


@dataclass
class SchemaPatch:
    name: str
    # Why odd-claude differs from the vendored schema (and the Log entry that decided it).
    why: str
    apply: Callable[[Any], None]


V2 = INTEGRATION_ROOT / "v2" / "schemas"
UPSTREAM = "-".join(["gentle", "ai"])  # vendored ids carry the upstream product prefix


# Renames applied while LOADING every schema document (the $ref closure included). They are text-level, so they are listed once:
#  - product prefix of the ids/consts: odd-claude owns its own namespace and hash domains (S3 decision, L5).
#  - reference commands are CLI lines; odd-claude's transitions name MCP tools (L34), the only three commands status emits.
def load_raw(ident: str) -> Any:
    with open(ident, encoding="utf-8") as f:
        text = f.read()
    text = (
        text.replace(f"{UPSTREAM}.review", "odd-claude.review")
        .replace(f'"^{UPSTREAM} review acknowledge-approved"', '"^review_acknowledge_approved$"')
        .replace(f'"^{UPSTREAM} review status(?: |$)"', '"^review_status$"')
        .replace(f'"^{UPSTREAM} review [a-z][a-z-]*"', '"^(review_start|review_complete|review_acknowledge_approved)$"')
    )
    return json.loads(text)


# L36: transition arguments are the review tools' own snake_case property names; the vendored acknowledge execution names them as CLI flags.
ARGUMENT_RENAMES = {"lineage": "lineage_id", "target": "target_identity", "expected-revision": "expected_revision"}


def load(ident: str) -> Any:
    schema = load_raw(str(ident))
    ack = (((schema.get("$defs") or {}).get("approved_acknowledgement_execution") or {}).get("properties") or {}).get("arguments", {}).get("prefixItems")
    for item in ack or []:
        c = item["properties"]["name"]
        c["const"] = ARGUMENT_RENAMES.get(c["const"], c["const"])
    return schema


# ---- the patches ----


def _consent_off_path(s: Any) -> None:
    s["properties"]["off_path"]["properties"]["command"]["const"] = OFF_PATH_COMMAND


def _consent_invocation(s: Any) -> None:
    s["$defs"]["choice"]["properties"]["invocation"]["pattern"] = r"^review_answer_consent --contract odd-claude\.review-integration/v2 .+ --consent (granted|declined|granted_session)$"


def _consent_session_choice(s: Any) -> None:
    c = s["properties"]["choices"]
    c["minItems"] = c["maxItems"] = 3
    c["prefixItems"].append({"$ref": "#/$defs/choice_granted_session"})
    s["$defs"]["choice_granted_session"] = {"allOf": [{"$ref": "#/$defs/choice"}], "properties": {"answer": {"const": "granted_session"}}}
    s["$defs"]["choice"]["properties"]["answer"]["enum"].append("granted_session")


CONSENT_PATCHES = [
    SchemaPatch("consent.off_path", "L34/L36: the off path is the real `odd-claude review-mode disable` of this installation, not the reference CLI line.", _consent_off_path),
    SchemaPatch("consent.session_choice", "S4c: the consent question has a third choice, the session standing permission (granted_session), that the reference schema does not know.", _consent_session_choice),
    SchemaPatch("consent.invocation", "L34/L36: a choice's invocation is the review_answer_consent tool call with its flag text, not a reference CLI line.", _consent_invocation),
]


def _drop_all_of(s: Any) -> None:
    del s["allOf"]


def _start_acknowledgement(s: Any) -> None:
    s["properties"]["acknowledgement"] = True


def _start_risk_vocab(s: Any) -> None:
    d = s["$defs"]["risk_reason"]["properties"]
    d["code"]["enum"].extend([
        "dependency_change", "ci_release_change", "hook_change", "contract_change", "credential_path", "permission_path", "network_access", "filesystem_deletion",
        "file_deletion", "binary_change", "symlink_change", "submodule_change",
    ])
    d["signal"]["enum"].extend(["dependency", "ci_release", "hooks", "contract", "credentials", "network", "data_loss"])


def _start_target_mode(s: Any) -> None:
    del s["dependentRequired"]["target_identity"]
    del s["dependentRequired"]["target_mode"]


START_PATCHES = [
    SchemaPatch("start.conditional-blocks", "L10(c): repository_context, next_transition and the changed-path manifest of start-v4 are not produced by START (status carries the next transition).", _drop_all_of),
    SchemaPatch("start.acknowledgement", "L10: the one-shot acknowledgement is odd-claude's own object {lineage_id,target_identity,expected_revision,token}, not the transition-execution shape.", _start_acknowledgement),
    SchemaPatch("start.risk-vocabulary", "U9 (risk.ts header): odd-claude adds reason codes and signals the reference does not have. The enums are EXTENDED with exactly those names (an unknown code still fails).", _start_risk_vocab),
    SchemaPatch("start.target-mode", "L10: target_identity travels without target_mode, which the reference schema defines only for the overlay kind.", _start_target_mode),
]


def _status_reason_rules(s: Any) -> None:
    del s["$defs"]["next_transition"]["allOf"]
    del s["$defs"]["transition_input"]["allOf"]


def _status_artifact_subject(s: Any) -> None:
    s["$defs"]["transition_input"]["properties"]["artifact_subject"] = True


def _status_consumed(s: Any) -> None:
    s["properties"]["consumed"] = True


def _status_collect_command(s: Any) -> None:
    s["$defs"]["transition_collection"]["properties"]["command"] = True
    s["$defs"]["transition_collection"]["properties"]["arguments"] = True


def _status_input_command(s: Any) -> None:
    s["$defs"]["transition_input"]["properties"]["command"] = True


STATUS_PATCHES = [
    SchemaPatch("status.authority-coupling", "L34: the reference couples authority and applicability to its own lineage model; odd-claude reports its compact-v2 lineage directly.", _drop_all_of),
    SchemaPatch("status.reason-rules", "L34: reason-specific rules of transitions that exist only in the reference engine (and the input-kind rules that go with them).", _status_reason_rules),
    SchemaPatch("status.artifact-subject", "L10(c)/U6: odd-claude's artifact subject has its own shape (artifact.ts, pinned by artifact.spec).", _status_artifact_subject),
    SchemaPatch("status.consumed", "L11/L12: `consumed` (status, reason-carrying) is an odd-claude extension reporting the receipt-verified consumption of the target.", _status_consumed),
    SchemaPatch("status.collect-command", "L36: a collect names the tool that admits it (`command`, `arguments`), because odd-claude transitions are executable by a client as given.", _status_collect_command),
    SchemaPatch("status.input-command", "L36: a transition input names the tool that takes it (`command`).", _status_input_command),
]


def violations(file: str, patches: list[SchemaPatch], skip: str | None, value: Any) -> list[str]:
    path = str(V2 / file)
    schema = clone(load(path))
    for p in patches:
        if p.name != skip:
            p.apply(schema)
    return validate(schema, value, path, load)


FILES = {
    "consent": ("consent-v3.schema.json", CONSENT_PATCHES),
    "start": ("start-v4.schema.json", START_PATCHES),
    "status": ("status-v5.schema.json", STATUS_PATCHES),
}


def schema_violations(kind: str, value: Any, skip: str | None = None) -> list[str]:
    """Violations of the vendored schema for `kind` with every patch applied, except the one named by `skip`."""
    return violations(FILES[kind][0], FILES[kind][1], skip, value)


# ---- own envelope shapes (no vendored schema) ----

SHA = re.compile(r"^sha256:[0-9a-f]{64}$")


def check_forecast(f: Any) -> None:
    assert isinstance(f, dict)
    assert f["horizon"] in ("partial", "terminal"), f"forecast horizon {f['horizon']}"
    assert isinstance(f["steps"], list) and len(f["steps"]) >= 1
    for i, s in enumerate(f["steps"]):
        assert s["step"] == i + 1
        assert s["kind"] in ("execute", "collect", "stop"), f"step kind {s['kind']}"
        assert s["description"] == REASON_DESCRIPTIONS.get(s["reason_code"]), f"step {s['reason_code']} carries its catalogued description"


def check_acknowledgement(a: Any) -> None:
    assert sorted(a.keys()) == ["expected_revision", "lineage_id", "target_identity", "token"]
    assert re.search(r"^review-[0-9a-f]{16}$", a["lineage_id"])
    assert SHA.search(a["target_identity"])
    assert SHA.search(a["expected_revision"])
    assert re.search(r"^[0-9a-f]{64}$", a["token"])


def check_ack_envelope(e: Any) -> None:
    assert e["schema"] == ACK_SCHEMA
    assert e["contract"] == REVIEW_CONTRACT
    assert e["operation"] == "review.acknowledge-approved"
    assert e["outcome"] == "acknowledged"
    assert e["state"] == "approved"
    assert e["burned"] is True
    ok, rest = validate_receipt(e["receipt"])
    errors = [] if ok else rest
    assert errors == [], f"the receipt validates and its receipt_hash re-derives: {errors}"
    assert e["receipt"]["lineage_id"] == e["lineage_id"]
    assert e["receipt"]["target_identity"] == e["target_identity"]


def check_capture(e: Any) -> None:
    assert e["schema"] == CAPTURE_SCHEMA
    assert e["contract"] == REVIEW_CONTRACT
    assert e["operation"] == "review.capture-result"
    assert e["outcome"] == "captured"
    assert re.search(r"^review-[0-9a-f]{16}$", e["lineage_id"])
    assert SHA.search(e["target_identity"])
    assert SHA.search(e["revision"])
    assert isinstance(e["pending_lenses"], list)
    if e["state"] == "approved":
        check_acknowledgement(e["acknowledgement"])
    else:
        assert "acknowledgement" not in e, "only an approved capture carries the one-shot token"


def check_status(e: Any) -> None:
    assert schema_violations("status", e) == []
    # the schema's reason-specific rules are patched out (status.reason-rules): the vocabulary is the engine's own catalogue
    assert e["next_transition"]["reason_code"] in REASON_DESCRIPTIONS, f"status reason {e['next_transition']['reason_code']} is catalogued"
    assert e["forecast"]["steps"][0]["kind"] == e["next_transition"]["kind"]
    assert e["forecast"]["steps"][0]["reason_code"] == e["next_transition"]["reason_code"]
    assert e["forecast"]["horizon"] == ("terminal" if e["next_transition"]["kind"] == "stop" else "partial")
    check_forecast(e["forecast"])


def check_start_outcome(e: Any) -> None:
    assert e["schema"] == OUTCOME_SCHEMA
    assert e["contract"] == REVIEW_CONTRACT
    assert e["operation"] == "review.start"
    assert e["outcome"] in ("declined", "not_due", "refused"), f"start outcome {e['outcome']}"
    assert e.get("reason_code") in REASON_DESCRIPTIONS or e["outcome"] == "refused", f"reason {e.get('reason_code')}"


def conform_envelope(e: Any) -> str:
    """The schema-id based dispatch of any envelope that carries a `schema` member. Returns the kind it was checked as."""
    schema = e.get("schema") if isinstance(e, dict) else None
    if schema == CONSENT_SCHEMA:
        assert schema_violations("consent", e) == []
        return "consent"
    if schema == START_SCHEMA:
        assert schema_violations("start", e) == []
        if e.get("acknowledgement") is not None:
            check_acknowledgement(e["acknowledgement"])
        assert (e.get("action") == "closed") == (e.get("risk_level") == "low"), "only a low-risk start closes at once"
        return "start"
    if schema == OUTCOME_SCHEMA:
        check_start_outcome(e)
        return "start-outcome"
    if schema == "odd-claude.review-integration.status/v5":
        check_status(e)
        return "status"
    if schema == CAPTURE_SCHEMA:
        check_capture(e)
        return "capture"
    if schema == ACK_SCHEMA:
        check_ack_envelope(e)
        return "ack"
    raise AssertionError(f"envelope with an unknown schema: {json.dumps(schema)}")


def conform_tool_body(tool: str, is_error: bool, body: Any) -> str:
    """Checks ONE tool result body. Returns a label of what it was checked as (for coverage assertions in the tests).
    Typed tool errors must carry {error:{code,message}} with a snake_case code; run outcomes are checked by their member envelopes."""
    if is_error:
        assert list(body.keys()) == ["error"], f"{tool}: an error result is exactly {{error}}"
        assert re.search(r"^[a-z][a-z0-9_]*$", body["error"]["code"]), f"{tool}: error code"
        assert isinstance(body["error"]["message"], str)
        return "error"
    if tool == "review_inspect":
        assert body["rdd_mode"]["effective"] in ("on", "off")
        assert isinstance(body["lineages"], list) and isinstance(body["unreadable"], list)
        for line in body["lineages"]:
            assert SHA.search(line["target_identity"])
        return "inspect"
    if tool == "review_assess":
        assert body["outcome"] in ("assessed", "not_due")
        return "assess"
    if isinstance(body.get("schema"), str):
        return conform_envelope(body)
    assert isinstance(body.get("outcome"), str), f"{tool}: a run result names its outcome"
    outcome = body["outcome"]
    if outcome == "forecast":
        check_forecast(body["forecast"])
        assert SHA.search(body["reviewer_run_binding"])
        assert len(body["reviewers"]) >= 1
        return "run:forecast"
    if outcome == "consent-required":
        conform_envelope(body["envelope"])
        return "run:consent-required"
    if outcome == "closed":
        check_ack_envelope(body["acknowledgement"])
        return "run:closed"
    if outcome == "captured":
        conform_envelope(body["capture"])
        return "run:captured"
    if outcome == "input-required":
        assert body["correction"]["ok"] is True
        assert isinstance(body["correction"]["allowed_paths"], list)
        return "run:input-required"
    if outcome == "stopped":
        assert body["reason_code"] in REASON_DESCRIPTIONS, f"stop reason {body['reason_code']}"
        return "run:stopped"
    if outcome == "not-due":
        return "run:not-due"
    raise AssertionError(f"{tool}: unexpected run outcome {outcome}")
