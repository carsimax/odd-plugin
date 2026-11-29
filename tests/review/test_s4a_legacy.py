import odd_claude.review.state as S
from review.test_run import r, sandbox, make_repo, assess, fake_runner, SEVERE, to_correction_required, FIXED_A, forecast_then_run, state_of, run_review, inp  # noqa: F401


def test_a_lineage_reopened_under_the_old_limit_never_gets_a_second_correction(r, monkeypatch):
    failing = {"riskAssessor": assess("medium"), "runner": fake_runner(findings={"risk": [SEVERE]}, validator_fails=True)[1]}
    lineage = to_correction_required(r, failing)
    r.write("a.txt", FIXED_A)
    monkeypatch.setattr(S, "MAX_CORRECTION_ATTEMPTS", 2)
    forecast_then_run(r, lineage, failing)
    monkeypatch.setattr(S, "MAX_CORRECTION_ATTEMPTS", 1)
    assert state_of(r, lineage)["correction_attempts"] == 1
    r.write("a.txt", "UNO\nTWO\nthree\nfour\nfive\n")
    out = run_review(inp(r, lineageId=lineage), {"riskAssessor": assess("medium"), "runner": fake_runner()[1]})
    assert (out["outcome"], out["code"], out["detail"]) == ("blocked", "correction_refused", "illegal_state")
    assert state_of(r, lineage)["correction_attempts"] == 1
