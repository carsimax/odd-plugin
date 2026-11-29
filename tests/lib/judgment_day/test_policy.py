"""S5a: port of upstream gentle-shell tests/review-policy-judgment-day.test.ts, case by case."""
import copy

import pytest
from odd_claude.lib.judgment_day.policy import (
    EVIDENCE_CLASS,
    REVIEW_MODE,
    REVIEW_PHASE,
    RESOLUTION_OUTCOME,
    TERMINAL_STATE,
    apply_judgment_day_fix,
    create_review_state,
    judgment_day_rejudgment_request,
    record_judgment_day_discovery,
    record_judgment_day_final_verification,
    record_judgment_day_rejudgment,
)

TREE = {"BASE": "1" * 40, "SNAPSHOT": "2" * 40, "FIX_ONE": "3" * 40, "FIX_TWO": "4" * 40}


def judgment_day_state(mode=REVIEW_MODE["JUDGMENT_DAY"]):
    return create_review_state(
        lineage_id="judgment-day-lineage",
        mode=mode,
        base_tree=TREE["BASE"],
        initial_review_tree=TREE["SNAPSHOT"],
        budget={
            "review_batches": 1, "review_actors": 2, "refuter_batches": 0, "fix_batches": 2, "validator_runs": 0,
            "final_verifications": 1, "judgment_rounds": 2, "judge_runs": 6,
        },
    )


def finding(id, severity="CRITICAL"):
    return {
        "id": id, "lens": "judgment-day", "location": "src/review.ts:42", "severity": severity, "status_at_freeze": "open",
        "evidence_class": EVIDENCE_CLASS["INFERENTIAL_SEVERE"], "evidence_claim": f"{id} has concrete user impact.",
    }


def test_explicit_judgment_day_starts_with_exactly_two_blind_judges_and_zero_refuters():
    discovered = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [finding("JD-A-001")], "judgeB": [finding("JD-B-001", "BLOCKER")]})
    assert discovered["phase"] == REVIEW_PHASE["JUDGMENT_COMPLETE"]
    c = discovered["counters"]
    assert (c["review_batches"], c["review_actors"], c["judge_runs"], c["refuter_batches"]) == (1, 2, 2, 0)
    assert discovered["active_finding_ids"] == ["JD-A-001", "JD-B-001"]
    with pytest.raises(ValueError, match=r"(?i)discovery.*only.*started"):
        record_judgment_day_discovery(discovered, {"judgeA": [], "judgeB": []})


def test_judgment_day_with_no_severe_findings_skips_fixes_and_rejudgment_then_verifies_once():
    ready = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [], "judgeB": []})
    assert ready["phase"] == REVIEW_PHASE["FINAL_VERIFICATION"]
    assert (ready["counters"]["fix_batches"], ready["counters"]["judgment_rounds"], ready["counters"]["judge_runs"]) == (0, 0, 2)
    with pytest.raises(ValueError, match=r"(?i)fix.*required"):
        judgment_day_rejudgment_request(ready)
    terminal = record_judgment_day_final_verification(ready, {"passed": True})
    assert terminal["terminal_state"] == TERMINAL_STATE["APPROVED"]
    assert terminal["counters"]["final_verifications"] == 1


def test_judgment_day_permits_at_most_two_scoped_fix_and_rejudgment_rounds():
    discovered = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [finding("JD-A-001")], "judgeB": []})
    fixed_one = apply_judgment_day_fix(discovered, {"candidateTree": TREE["FIX_ONE"], "fixedIds": ["JD-A-001"], "fixDiff": "round one fix"})
    request_one = judgment_day_rejudgment_request(fixed_one)
    assert request_one["requested_ids"] == ["JD-A-001"]
    assert request_one["fix_diff"] == "round one fix"
    round_one = record_judgment_day_rejudgment(fixed_one, {
        "request": request_one,
        "judgeAResults": [{"id": "JD-A-001", "outcome": RESOLUTION_OUTCOME["CORROBORATED"]}],
        "judgeBResults": [{"id": "JD-A-001", "outcome": RESOLUTION_OUTCOME["VERIFIED"]}],
    })
    assert round_one["phase"] == REVIEW_PHASE["JUDGMENT_COMPLETE"]
    assert round_one["active_finding_ids"] == ["JD-A-001"]
    c = round_one["counters"]
    assert (c["fix_batches"], c["judgment_rounds"], c["judge_runs"], c["refuter_batches"]) == (1, 1, 4, 0)

    fixed_two = apply_judgment_day_fix(round_one, {"candidateTree": TREE["FIX_TWO"], "fixedIds": ["JD-A-001"], "fixDiff": "round two fix"})
    request_two = judgment_day_rejudgment_request(fixed_two)
    verified = [{"id": "JD-A-001", "outcome": RESOLUTION_OUTCOME["VERIFIED"]}]
    round_two = record_judgment_day_rejudgment(fixed_two, {"request": request_two, "judgeAResults": verified, "judgeBResults": verified})
    assert round_two["phase"] == REVIEW_PHASE["FINAL_VERIFICATION"]
    assert round_two["active_finding_ids"] == []
    c = round_two["counters"]
    assert (c["fix_batches"], c["judgment_rounds"], c["judge_runs"], c["refuter_batches"]) == (2, 2, 6, 0)
    assert record_judgment_day_final_verification(round_two, {"passed": True})["terminal_state"] == TERMINAL_STATE["APPROVED"]


def test_findings_surviving_round_two_escalate_and_expose_no_third_round_edge():
    discovered = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [finding("JD-A-001")], "judgeB": []})
    fix_one = apply_judgment_day_fix(discovered, {"candidateTree": TREE["FIX_ONE"], "fixedIds": ["JD-A-001"], "fixDiff": "first"})
    corroborated = [{"id": "JD-A-001", "outcome": RESOLUTION_OUTCOME["CORROBORATED"]}]
    round_one = record_judgment_day_rejudgment(fix_one, {"request": judgment_day_rejudgment_request(fix_one), "judgeAResults": corroborated, "judgeBResults": corroborated})
    fix_two = apply_judgment_day_fix(round_one, {"candidateTree": TREE["FIX_TWO"], "fixedIds": ["JD-A-001"], "fixDiff": "second"})
    exhausted = record_judgment_day_rejudgment(fix_two, {
        "request": judgment_day_rejudgment_request(fix_two),
        "judgeAResults": corroborated,
        "judgeBResults": [{"id": "JD-A-001", "outcome": RESOLUTION_OUTCOME["VERIFIED"]}],
    })
    assert exhausted["phase"] == REVIEW_PHASE["FINAL_VERIFICATION"]
    assert "survived Judgment Day round two" in exhausted["escalation_reasons"][-1]
    with pytest.raises(ValueError, match=r"(?i)fix.*only.*judgment-complete"):
        apply_judgment_day_fix(exhausted, {"candidateTree": TREE["FIX_TWO"], "fixedIds": ["JD-A-001"], "fixDiff": "forbidden third"})
    assert record_judgment_day_final_verification(exhausted, {"passed": True})["terminal_state"] == TERMINAL_STATE["ESCALATED"]


def test_judgment_day_reducer_rejects_ordinary_mode_without_changing_its_counters():
    ordinary = judgment_day_state(REVIEW_MODE["ORDINARY"])
    before = copy.deepcopy(ordinary["counters"])
    with pytest.raises(ValueError, match=r"(?i)Judgment Day reducer requires judgment-day mode"):
        record_judgment_day_discovery(ordinary, {"judgeA": [], "judgeB": []})
    assert ordinary["counters"] == before


# Beyond the upstream cases: the reducer's own rules that the upstream tests leave implicit.
def test_reducer_does_not_mutate_its_input_and_enforces_the_fixed_budget():
    state = judgment_day_state()
    snapshot = copy.deepcopy(state)
    record_judgment_day_discovery(state, {"judgeA": [finding("JD-A-001")], "judgeB": []})
    assert state == snapshot
    bad = copy.deepcopy(state)
    bad["budget"]["fix_batches"] = 3
    with pytest.raises(ValueError, match="invalid immutable budget"):
        record_judgment_day_discovery(bad, {"judgeA": [], "judgeB": []})


def test_fix_must_address_every_survivor_and_omissions_or_additions_are_recorded_as_escalation_reasons():
    discovered = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [finding("JD-A-001"), finding("JD-A-002")], "judgeB": []})
    with pytest.raises(ValueError, match="every surviving finding in one batch"):
        apply_judgment_day_fix(discovered, {"candidateTree": TREE["FIX_ONE"], "fixedIds": ["JD-A-001"], "fixDiff": "d"})
    with pytest.raises(ValueError, match="candidate tree must be resolved"):
        apply_judgment_day_fix(discovered, {"candidateTree": "nope", "fixedIds": ["JD-A-001", "JD-A-002"], "fixDiff": "d"})
    fixed = apply_judgment_day_fix(discovered, {"candidateTree": TREE["FIX_ONE"], "fixedIds": ["JD-A-001", "JD-A-002"], "fixDiff": "d"})
    request = judgment_day_rejudgment_request(fixed)
    verified = lambda i: {"id": i, "outcome": RESOLUTION_OUTCOME["VERIFIED"]}  # noqa: E731
    out = record_judgment_day_rejudgment(fixed, {
        "request": request,
        "judgeAResults": [verified("JD-A-001"), verified("JD-A-001"), verified("JD-Z-009")],
        "judgeBResults": [verified("JD-A-001"), verified("JD-A-002")],
    })
    assert out["escalation_reasons"] == [
        "Judge A duplicated finding JD-A-001.", "Judge A attempted to add new finding JD-Z-009.", "Judge A omitted requested finding JD-A-002.",
    ]
    assert out["active_finding_ids"] == ["JD-A-002"]
    assert record_judgment_day_final_verification(record_judgment_day_rejudgment(fixed, {
        "request": request, "judgeAResults": [verified("JD-A-001"), verified("JD-A-002")], "judgeBResults": [verified("JD-A-001"), verified("JD-A-002")],
    }), {"passed": False, "reason": "tests red"})["escalation_reasons"] == ["tests red"]
    with pytest.raises(ValueError, match="exact frozen rows and fix diff"):
        record_judgment_day_rejudgment(fixed, {"request": {**request, "fix_diff": "other"}, "judgeAResults": [], "judgeBResults": []})


def test_rejudgment_refuses_a_request_that_does_not_preserve_the_frozen_rows_and_fix_diff():
    s = record_judgment_day_discovery(judgment_day_state(), {"judgeA": [finding("JD-A-001")], "judgeB": []})
    s = apply_judgment_day_fix(s, {"candidateTree": "3" * 40, "fixedIds": ["JD-A-001"], "fixDiff": "d"})
    req = {**judgment_day_rejudgment_request(s), "round": 99}
    with pytest.raises(ValueError, match="Re-judgment request must preserve exact frozen rows and fix diff"):
        record_judgment_day_rejudgment(s, {"request": req, "judgeAResults": [], "judgeBResults": []})
