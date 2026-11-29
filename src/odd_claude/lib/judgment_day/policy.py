"""Judgment Day reducer: port of gentle-shell lib/review-policy-judgment-day.ts (plus the few review-transaction helpers it uses).

Pure functions over a state dict: each transition deep-copies its input and returns the next state, or raises ValueError (same messages as
upstream). Fixed budget: one discovery batch of two blind judges, no refuters, two fix batches, two re-judgment rounds, six judge runs and one
final verification. Findings still open after round two escalate; no third round exists. Input dict keys keep the upstream names
(`judgeA`, `judgeB`, `candidateTree`, `fixedIds`, `fixDiff`, `judgeAResults`, `judgeBResults`)."""
import copy
import hashlib
import re

from ...review.canonical import canonical_json

REVIEW_MODE = {"ORDINARY": "ordinary", "JUDGMENT_DAY": "judgment-day"}
REVIEW_PHASE = {
    "STARTED": "started", "FIX_COMPLETE": "fix-complete", "FINAL_VERIFICATION": "final-verification",
    "JUDGMENT_COMPLETE": "judgment-complete", "TERMINAL": "terminal",
}
TERMINAL_STATE = {"APPROVED": "approved", "ESCALATED": "escalated"}
EVIDENCE_CLASS = {"DETERMINISTIC": "deterministic", "INFERENTIAL_SEVERE": "inferential-severe", "INFO": "info"}
RESOLUTION_OUTCOME = {"CORROBORATED": "corroborated", "REFUTED": "refuted", "INCONCLUSIVE": "inconclusive", "VERIFIED": "verified", "REGRESSION": "regression"}
FROZEN_SEVERITIES = ("BLOCKER", "CRITICAL", "WARNING", "SUGGESTION")

JUDGMENT_DAY_BUDGET = {
    "review_batches": 1, "review_actors": 2, "refuter_batches": 0, "fix_batches": 2, "validator_runs": 0,
    "final_verifications": 1, "judgment_rounds": 2, "judge_runs": 6,
}
_COUNTER_KEYS = tuple(JUDGMENT_DAY_BUDGET)
_OBJECT_ID = re.compile(r"[0-9a-f]{40,64}")
_SEVERE = ("BLOCKER", "CRITICAL")
_FROZEN_LENSES = ("review-risk", "review-resilience", "review-readability", "review-reliability", "judgment-day")


def canonical_hash(value) -> str:
    """Lowercase hex SHA-256 of the canonical compact, sorted-keys JSON (upstream `canonicalHash`)."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _sorted(xs) -> list[str]:
    return sorted(xs, key=lambda s: s.encode("utf-16-be", "surrogatepass"))


def create_review_state(*, lineage_id: str, mode: str, base_tree: str, initial_review_tree: str, budget: dict) -> dict:
    """A fresh `started` state with zero counters (the part of upstream `createReviewState` the reducer needs)."""
    return {
        "schema": "odd-claude.review-state/jd-v1", "lineage_id": lineage_id, "mode": mode, "revision": 0, "phase": REVIEW_PHASE["STARTED"],
        "base_tree": base_tree, "initial_review_tree": initial_review_tree, "current_candidate_tree": initial_review_tree,
        "budget": copy.deepcopy(budget), "counters": {k: 0 for k in _COUNTER_KEYS},
    }


def create_frozen_ledger(rows: list[dict]) -> dict:
    """Upstream `createFrozenLedger`: validates, normalizes severe rows to open and the rest to info, sorts by ID (code-unit order; upstream
    uses `localeCompare`, which differs only for IDs outside the JD ID grammar (lowercase, underscores)) and hashes the canonical rows."""
    normalized = []
    for row in copy.deepcopy(rows):
        if not isinstance(row.get("id"), str) or row["id"].strip() == "":
            raise ValueError("Frozen finding ID must be non-empty")
        if row.get("lens") not in _FROZEN_LENSES:
            raise ValueError(f"Unsupported frozen finding lens: {row.get('lens')}")
        if row.get("severity") not in FROZEN_SEVERITIES:
            raise ValueError(f"Unsupported frozen finding severity: {row.get('severity')}")
        if row.get("status_at_freeze") not in ("open", "refuted", "info"):
            raise ValueError(f"Unsupported frozen finding status: {row.get('status_at_freeze')}")
        if row.get("evidence_class") not in EVIDENCE_CLASS.values():
            raise ValueError(f"Unsupported frozen evidence class: {row.get('evidence_class')}")
        if not isinstance(row.get("location"), str) or row["location"].strip() == "":
            raise ValueError(f"Frozen finding {row['id']} requires an exact location")
        if not isinstance(row.get("evidence_claim"), str) or row["evidence_claim"].strip() == "":
            raise ValueError(f"Frozen finding {row['id']} requires a concrete evidence claim")
        severe = row["severity"] in _SEVERE
        normalized.append({
            **row, "status_at_freeze": "open" if severe else "info",
            "evidence_class": (EVIDENCE_CLASS["INFERENTIAL_SEVERE"] if row["evidence_class"] == EVIDENCE_CLASS["INFO"] else row["evidence_class"]) if severe else EVIDENCE_CLASS["INFO"],
        })
    ordered = sorted(normalized, key=lambda r: r["id"].encode("utf-16-be", "surrogatepass"))
    for a, b in zip(ordered, ordered[1:]):
        if a["id"] == b["id"]:
            raise ValueError(f"Duplicate frozen finding ID: {b['id']}")
    return {"schema": "gentle-ai.review-frozen-ledger/v1", "rows": ordered, "frozen_ledger_hash": canonical_hash(ordered)}


def _assert_judgment_day_mode(state: dict) -> None:
    if state.get("mode") != REVIEW_MODE["JUDGMENT_DAY"]:
        raise ValueError("Judgment Day reducer requires judgment-day mode")
    if state.get("terminal_state") is not None or state.get("phase") == REVIEW_PHASE["TERMINAL"]:
        raise ValueError("Judgment Day transaction is already terminal")
    if any(state["budget"].get(k) != v for k, v in JUDGMENT_DAY_BUDGET.items()):
        raise ValueError("Judgment Day state has an invalid immutable budget")


def _increment(state: dict, key: str, amount: int = 1) -> None:
    nxt = state["counters"][key] + amount
    if nxt > state["budget"][key]:
        raise ValueError(f"Judgment Day budget exceeded: {key}")
    state["counters"][key] = nxt


def _append_reasons(state: dict, reasons: list[str]) -> None:
    if reasons:
        state["escalation_reasons"] = [*state.get("escalation_reasons", []), *reasons]


def _severe_ids(rows: list[dict]) -> list[str]:
    return _sorted(r["id"] for r in rows if r["severity"] in _SEVERE and r["status_at_freeze"] == "open")


def record_judgment_day_discovery(state: dict, input: dict) -> dict:
    _assert_judgment_day_mode(state)
    if state["phase"] != REVIEW_PHASE["STARTED"]:
        raise ValueError("Judgment Day discovery is allowed only from started phase")
    if any(r.get("lens") != "judgment-day" for r in [*input["judgeA"], *input["judgeB"]]):
        raise ValueError("Judgment Day discovery accepts only judgment-day lens rows")
    nxt = copy.deepcopy(state)
    nxt["frozen_ledger"] = create_frozen_ledger([*input["judgeA"], *input["judgeB"]])
    nxt["active_finding_ids"] = _severe_ids(nxt["frozen_ledger"]["rows"])
    _increment(nxt, "review_batches")
    _increment(nxt, "review_actors", 2)
    _increment(nxt, "judge_runs", 2)
    nxt["phase"] = REVIEW_PHASE["FINAL_VERIFICATION"] if not nxt["active_finding_ids"] else REVIEW_PHASE["JUDGMENT_COMPLETE"]
    return nxt


def apply_judgment_day_fix(state: dict, input: dict) -> dict:
    _assert_judgment_day_mode(state)
    if state["phase"] != REVIEW_PHASE["JUDGMENT_COMPLETE"]:
        raise ValueError("Judgment Day fix is allowed only from judgment-complete phase")
    if not _OBJECT_ID.fullmatch(input["candidateTree"]):
        raise ValueError("Judgment Day fix candidate tree must be resolved")
    if len(input["fixDiff"]) == 0:
        raise ValueError("Judgment Day fix must bind a non-empty diff")
    required = _sorted(state.get("active_finding_ids", []))
    fixed = _sorted(set(input["fixedIds"]))
    if canonical_hash(required) != canonical_hash(fixed):
        raise ValueError("Judgment Day fix must address every surviving finding in one batch")
    nxt = copy.deepcopy(state)
    _increment(nxt, "fix_batches")
    nxt["current_candidate_tree"] = input["candidateTree"]
    nxt["fix_record"] = {"candidate_tree": input["candidateTree"], "fixed_ids": fixed, "fix_diff": input["fixDiff"], "fix_diff_hash": canonical_hash(input["fixDiff"])}
    nxt["phase"] = REVIEW_PHASE["FIX_COMPLETE"]
    return nxt


def judgment_day_rejudgment_request(state: dict) -> dict:
    _assert_judgment_day_mode(state)
    if state["phase"] != REVIEW_PHASE["FIX_COMPLETE"] or not state.get("fix_record"):
        raise ValueError("A Judgment Day fix is required before re-judgment")
    if not state.get("frozen_ledger"):
        raise ValueError("Re-judgment requires a frozen ledger")
    requested_ids = _sorted(state.get("active_finding_ids", []))
    frozen_rows = [r for r in state["frozen_ledger"]["rows"] if r["id"] in requested_ids]
    if len(frozen_rows) != len(requested_ids):
        raise ValueError("Re-judgment IDs do not resolve to exact frozen rows")
    fix = state["fix_record"]
    return {
        "requested_ids": requested_ids, "frozen_rows": copy.deepcopy(frozen_rows), "frozen_ledger_hash": state["frozen_ledger"]["frozen_ledger_hash"],
        "fix_diff": fix["fix_diff"], "fix_diff_hash": fix["fix_diff_hash"], "candidate_tree": fix["candidate_tree"], "round": state["counters"]["judgment_rounds"] + 1,
    }


def _collect_judge_results(judge: str, results: list[dict], expected_ids: list[str]):
    by_id: dict[str, str] = {}
    resolutions: list[dict] = []
    reasons: list[str] = []
    for r in results:
        if r["id"] not in expected_ids:  # list, not set: the omitted-ID reasons keep the requested order
            reasons.append(f"{judge} attempted to add new finding {r['id']}.")
            continue
        if r["id"] in by_id:
            reasons.append(f"{judge} duplicated finding {r['id']}.")
            continue
        if r["outcome"] not in (RESOLUTION_OUTCOME["VERIFIED"], RESOLUTION_OUTCOME["CORROBORATED"], RESOLUTION_OUTCOME["REGRESSION"]):
            reasons.append(f"{judge} returned an invalid outcome for {r['id']}.")
            continue
        by_id[r["id"]] = r["outcome"]
        resolutions.append({"id": r["id"], "outcome": r["outcome"], "source": "judge"})
    reasons.extend(f"{judge} omitted requested finding {i}." for i in expected_ids if i not in by_id)
    return by_id, resolutions, reasons


def record_judgment_day_rejudgment(state: dict, input: dict) -> dict:
    _assert_judgment_day_mode(state)
    if state["phase"] != REVIEW_PHASE["FIX_COMPLETE"]:
        raise ValueError("Judgment Day re-judgment is allowed only after a fix")
    expected = judgment_day_rejudgment_request(state)
    if canonical_hash(input["request"]) != canonical_hash(expected):
        raise ValueError("Re-judgment request must preserve exact frozen rows and fix diff")
    ids = expected["requested_ids"]
    a_by, a_res, a_reasons = _collect_judge_results("Judge A", input["judgeAResults"], ids)
    b_by, b_res, b_reasons = _collect_judge_results("Judge B", input["judgeBResults"], ids)
    survivors = [i for i in ids if a_by.get(i) != "verified" or b_by.get(i) != "verified"]
    nxt = copy.deepcopy(state)
    _increment(nxt, "judgment_rounds")
    _increment(nxt, "judge_runs", 2)
    nxt["resolutions"] = [*nxt.get("resolutions", []), *a_res, *b_res]
    nxt["active_finding_ids"] = survivors
    _append_reasons(nxt, [*a_reasons, *b_reasons])
    if survivors and nxt["counters"]["judgment_rounds"] >= 2:
        _append_reasons(nxt, [f"Findings {', '.join(survivors)} survived Judgment Day round two; no third round is allowed."])
        nxt["phase"] = REVIEW_PHASE["FINAL_VERIFICATION"]
    elif survivors:
        nxt["phase"] = REVIEW_PHASE["JUDGMENT_COMPLETE"]
    else:
        nxt["phase"] = REVIEW_PHASE["FINAL_VERIFICATION"]
    return nxt


def record_judgment_day_final_verification(state: dict, input: dict) -> dict:
    if state.get("mode") != REVIEW_MODE["JUDGMENT_DAY"]:
        raise ValueError("Judgment Day reducer requires judgment-day mode")
    if state["phase"] != REVIEW_PHASE["FINAL_VERIFICATION"]:
        raise ValueError("Judgment Day final verification is allowed only from final-verification phase")
    _assert_judgment_day_mode(state)
    nxt = copy.deepcopy(state)
    _increment(nxt, "final_verifications")
    if not input["passed"]:
        _append_reasons(nxt, [input.get("reason") or "Final verification failed."])
    nxt["final_candidate_tree"] = nxt["current_candidate_tree"]
    nxt["terminal_state"] = TERMINAL_STATE["APPROVED"] if input["passed"] and not nxt.get("escalation_reasons") else TERMINAL_STATE["ESCALATED"]
    nxt["phase"] = REVIEW_PHASE["TERMINAL"]
    return nxt
