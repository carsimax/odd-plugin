"""Port of oracle.spec.ts: plumbing (isolation env, telemetry off, version capture), the mapping table, the support/divergence tables, the CLI options,
and the journeys executed against the REAL upstream binary (skipped with a clear message when it is absent; the binary never calls a model: its reviewers run through the fake `claude`)."""
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from bench.odd_bench.cli import output_paths, parse_run
from bench.odd_bench.journey import JourneyDef, expected_projection, run_journey, to_journey
from bench.odd_bench.journeys import JOURNEY_DEFS
from bench.odd_bench.metrics import blocks_total
from bench.odd_bench.process import run_process
from bench.odd_bench.report import build_result
from bench.odd_bench.sandbox import create_sandbox
from bench.odd_bench.schema import validate_result
from bench.odd_bench.subjects.oracle import (
    DIVERGENCES, MAPPING, ORACLE_DEFAULT_BINARY, capture_oracle_version, invocation_args, map_value, oracle_available, oracle_binary_path, oracle_env, oracle_expected, oracle_subject, oracle_unsupported_reason, refusal_reason,
)

ROOT = Path(__file__).resolve().parents[2]
BY_ID = {d.id: d for d in JOURNEY_DEFS}
needs_binary = pytest.mark.skipif(not oracle_available(), reason=f"oracle binary not found at {oracle_binary_path()}: set ODD_BENCH_ORACLE_BIN to run the oracle journeys")


def test_the_oracle_env_is_the_sandbox_env_plus_the_products_own_switches_telemetry_off_at_three_levels(monkeypatch):
    for k, v in {"ANTHROPIC_API_KEY": "dummy-not-a-secret", "CLAUDE_CODE_OAUTH_TOKEN": "dummy", "AWS_PROFILE": "dummy", "GENTLE_AI_TELEMETRY": "1", "DO_NOT_TRACK": "0", "GENTLE_AI_TELEMETRY_ENDPOINT": "https://real.example/", "GENTLE_AI_HOME": "/nonexistent/real"}.items():
        monkeypatch.setenv(k, v)
    sb = create_sandbox()
    try:
        env = oracle_env(sb.env)
        assert env["DO_NOT_TRACK"] == "1", "first kill switch in the product's precedence order"
        assert env["GENTLE_AI_TELEMETRY"] == "0", "second kill switch"
        assert re.match(r"^http://127\.0\.0\.1:9/", env["GENTLE_AI_TELEMETRY_ENDPOINT"]), "the collector endpoint is a closed loopback port, never the real server"
        assert [k for k in env if re.match(r"^(ANTHROPIC_|AWS_|CLAUDE_CODE)", k)] == []
        assert sorted(k for k in env if k.startswith("GENTLE")) == ["GENTLE_AI_TELEMETRY", "GENTLE_AI_TELEMETRY_ENDPOINT"]
        for k in ("HOME", "USERPROFILE", "ODD_CLAUDE_DATA", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "GIT_CONFIG_GLOBAL"):
            assert env[k].startswith(sb.root + "/"), f"{k}={env[k]} is inside the sandbox"
        assert env["PATH"].startswith(sb.root + "/bin:"), "the git counter and the fake claude come first on PATH"
        child = json.loads(run_process(sys.executable, ["-c", "import json, os; print(json.dumps(dict(os.environ)))"], cwd=sb.repo, env=env, deadline_ms=10_000).stdout)
        assert not {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_PROFILE", "GENTLE_AI_HOME"} & set(child)
        assert (child["DO_NOT_TRACK"], child["GENTLE_AI_TELEMETRY"]) == ("1", "0")
    finally:
        sb.cleanup()


def test_the_default_oracle_binary_is_the_pinned_4_6_0_install_overridable_with_odd_bench_oracle_bin(monkeypatch):
    assert re.search(r"gentle-ai-4\.6\.0/bin/gentle-ai$", ORACLE_DEFAULT_BINARY)
    monkeypatch.setenv("ODD_BENCH_ORACLE_BIN", "/x/y")
    assert oracle_binary_path() == "/x/y"
    monkeypatch.delenv("ODD_BENCH_ORACLE_BIN")
    assert oracle_binary_path() == ORACLE_DEFAULT_BINARY


def test_the_default_binary_lives_under_the_current_users_home_with_no_username_in_the_source_or_the_docs():
    assert ORACLE_DEFAULT_BINARY == str(Path.home() / ".local/share/odd-claude-oracle/gentle-ai-4.6.0/bin/gentle-ai")
    user = os.environ.get("USER") or Path.home().name
    for f in [*(ROOT / "bench" / "odd_bench").rglob("*.py"), ROOT / "docs" / "bench.md", ROOT / "docs" / "eval" / "README.md"]:
        assert f"/Users/{user}" not in f.read_text(), f


@needs_binary
def test_the_real_binary_run_in_the_oracle_env_reports_its_version_and_sees_telemetry_disabled_by_each_switch():
    assert re.match(r"^\d+\.\d+\.\d+", capture_oracle_version()), "version recorded for the run metadata"
    sb = create_sandbox()
    try:
        def status(env):
            return json.loads(run_process(oracle_binary_path(), ["telemetry", "status", "--json"], cwd=sb.repo, env=env, deadline_ms=20_000).stdout)

        full = status(oracle_env(sb.env))
        assert [full["enabled"], full["source"]] == [False, "DO_NOT_TRACK"]
        without_first = {k: v for k, v in oracle_env(sb.env).items() if k != "DO_NOT_TRACK"}
        second = status(without_first)
        assert [second["enabled"], second["source"]] == [False, "GENTLE_AI_TELEMETRY"], "either switch alone disables it"
        assert os.path.exists(f"{sb.home}/.gentle-ai"), "the product keeps its state under the sandbox HOME"
    finally:
        sb.cleanup()


def test_a_missing_oracle_binary_is_reported_not_faked(monkeypatch):
    monkeypatch.setenv("ODD_BENCH_ORACLE_BIN", "/nonexistent/gentle-ai")
    with pytest.raises(FileNotFoundError):
        capture_oracle_version()
    row = run_journey(to_journey(BY_ID["low-risk-closes-with-zero-lenses"], oracle_subject))
    assert row["status"] == "failed" and "oracle binary not found: /nonexistent/gentle-ai" in row["reason"]


# ---- the mapping table ----

def test_the_mapping_table_has_one_commented_row_per_upstream_value_and_maps_into_the_odd_vocabulary_only():
    assert len({f"{r['kind']}|{r['upstream']}" for r in MAPPING}) == len(MAPPING), "one row per (kind, upstream value)"
    for r in MAPPING:
        assert len(r["comment"]) >= 8, f"row {r['kind']}:{r['upstream']} carries its comment"
    vocab = {"risk": ["low", "medium", "high"], "start": ["closed", "consent_required", "consented", "declined"], "capture": ["approved", "correction_required", "escalated"], "next": ["start", "acknowledge", "validate", "collect", "stop"], "gate": ["allow", "deny"], "reminder": ["remind", "silent"]}
    for r in (x for x in MAPPING if x["kind"] != "refusal"):
        assert r["odd"] in vocab[r["kind"]], f"{r['kind']}:{r['upstream']} -> {r['odd']}"
    used = {s["expect"].get("reason") for d in JOURNEY_DEFS for s in d.steps if s["expect"].get("reason")}
    for reason in ("binding_drift", "unchanged_candidate"):
        assert reason in used and any(r["kind"] == "refusal" and r["odd"] == reason for r in MAPPING), reason


def test_mapping_documented_rows_translate_an_unknown_upstream_value_is_an_error_an_unknown_refusal_keeps_a_visible_name():
    assert [map_value("risk", "passive"), map_value("start", "created"), map_value("next", "execute:review.acknowledge-approved"), map_value("gate", "unmanaged"), map_value("gate", "disabled/unmanaged"), map_value("reminder", "block"), map_value("reminder", "")] == ["low", "consented", "acknowledge", "allow", "allow", "remind", "silent"]
    with pytest.raises(ValueError, match='no risk row for "catastrophic"'):
        map_value("risk", "catastrophic")
    assert [refusal_reason("stale_target_identity"), refusal_reason("corrected_candidate_unavailable"), refusal_reason("rdd_disabled")] == ["binding_drift", "unchanged_candidate", "oracle:rdd_disabled"]


def test_printed_invocations_split_into_arguments_the_way_a_shell_would():
    assert invocation_args("gentle-ai review start --cwd '/tmp/a b' --consent granted") == ["review", "start", "--cwd", "/tmp/a b", "--consent", "granted"]
    assert invocation_args("gentle-ai review status --lineage=x --next-transition=true") == ["review", "status", "--lineage=x", "--next-transition=true"]


# ---- what the oracle cannot express, and where it differs ----

def test_unsupported_no_shared_journey_needs_a_delivery_denial_so_the_oracle_supports_them_all():
    assert [d.id for d in JOURNEY_DEFS if oracle_unsupported_reason(d) is not None] == []
    denying = JourneyDef(id="x", description="x" * 30, fixture={"change": "none"}, steps=[{"do": {"kind": "gateCheck", "command": "push"}, "expect": {"outcome": "deny", "gate": "deny", "reason": "review_due"}}])
    assert re.search(r"non-deciding.*delivery=unmanaged", oracle_unsupported_reason(denying))
    assert to_journey(BY_ID["gate-push-denied-unreviewed-high-risk"], oracle_subject).unsupported is None


def test_divergences_the_oracles_expected_projection_differs_only_in_the_declared_steps_and_the_default_rdd_mode():
    for d in JOURNEY_DEFS:
        shared, own = expected_projection(d)["steps"], oracle_expected(d)["steps"]
        for i, step in enumerate(own):
            if step == shared[i]:
                continue
            declared = any(x["journey"] == d.id and x["step"] == i for x in DIVERGENCES)
            default_mode = d.steps[i]["do"]["kind"] == "inspect" and step.get("mode") == "on" and shared[i].get("mode") == "off"
            assert declared or default_mode, f"{d.id} step {i} differs without a declaration"
    for x in DIVERGENCES:
        assert x["step"] < len(BY_ID[x["journey"]].steps) and len(x["comment"]) > 8
    assert oracle_expected(BY_ID["rdd-mode-global-and-clone-scopes"])["steps"][2]["mode"] == "off", "a mode the journey itself switched is not the product default"
    assert oracle_expected(BY_ID["consent-declined-creates-no-review"])["steps"][2]["mode"] == "on"


def test_cli_subject_selects_odd_default_oracle_or_both_both_writes_two_results_side_by_side():
    assert parse_run(["--out", "r.json"]) == {"out": "r.json", "only": [], "subject": "odd"}
    assert parse_run(["--out", "r.json", "--subject", "both"])["subject"] == "both"
    assert "--subject must be odd, oracle or both" in parse_run(["--out", "r.json", "--subject", "upstream"])["error"]
    assert "usage: python -m bench run --out" in parse_run([])["error"]
    assert output_paths("/tmp/x/r.json", "oracle") == {"oracle": "/tmp/x/r.json"}
    assert output_paths("/tmp/x/r.json", "both") == {"odd": "/tmp/x/r.odd.json", "oracle": "/tmp/x/r.oracle.json"}


def test_run_subject_oracle_without_the_binary_exits_2_with_the_hint(monkeypatch, capsys, tmp_path):
    from bench.odd_bench import cli

    monkeypatch.setenv("ODD_BENCH_ORACLE_BIN", "/nonexistent/gentle-ai")
    assert cli.main(["run", "--subject", "oracle", "--out", str(tmp_path / "o.json")]) == 2
    assert "oracle binary not found: /nonexistent/gentle-ai (set ODD_BENCH_ORACLE_BIN, or use --subject odd)" in capsys.readouterr().err
    assert cli.main(["run", "--out", str(tmp_path / "o.json"), "--journey", "no-such-journey"]) == 2
    assert "unknown journey: no-such-journey" in capsys.readouterr().err


# ---- the journeys, against the real binary ----

@pytest.fixture(scope="module")
def oracle_runs():
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(zip(BY_ID, pool.map(lambda d: run_journey(to_journey(d, oracle_subject)), JOURNEY_DEFS), strict=True))


@needs_binary
@pytest.mark.parametrize("id_", list(BY_ID))
def test_oracle_runs_journey_and_its_normalized_projection_is_the_oracles_expected_one(oracle_runs, id_):
    d, row = BY_ID[id_], oracle_runs[id_]
    assert row.get("ref_id") == d.ref_id
    reason = oracle_unsupported_reason(d)
    if reason is not None:
        assert [row["status"], row["reason"], row["outcome"], row["metrics"]] == ["unsupported", reason, None, None]
        return
    assert row["status"] == "passed", row
    assert row["outcome"] == oracle_expected(d)
    m = row["metrics"]
    assert m["commands_to_completion"]["value"] >= 1
    ops = list(m["latency"])
    assert ops and all(re.fullmatch(r"cli\.[a-z_]+", o) for o in ops), f"latency per operation: {ops}"
    for o in ops:
        s = m["latency"][o]
        assert s["samples"] >= 1 and s["median_ms"] > 0 and s["p95_ms"] >= s["median_ms"], o


@needs_binary
def test_oracle_accounting_low_risk_runs_no_model_and_asks_no_human_medium_asks_once_high_runs_four(oracle_runs):
    low = oracle_runs["low-risk-closes-with-zero-lenses"]["metrics"]
    # assess, the selectorless status the entry rule requires, start, acknowledge
    assert [low["model_runs"]["value"], low["human_prompts"]["value"], low["manual_tokens"]["value"], low["commands_to_completion"]["value"], blocks_total(low["blocks"]["value"])] == [0, 0, 0, 4, 0]
    assert low["git_subprocesses"]["value"] >= 1 and low["model_runs"]["derivation"] == "measured"
    medium = oracle_runs["medium-risk-one-lens-consent-capture-ack"]["metrics"]
    assert [medium["model_runs"]["value"], medium["human_prompts"]["value"], medium["commands_to_completion"]["value"], blocks_total(medium["blocks"]["value"])] == [1, 1, 7, 0]
    assert medium["manual_tokens"]["value"] == -(-len(b"yes, review this change") // 4)
    high = oracle_runs["high-risk-four-lens-group"]["metrics"]
    assert [high["model_runs"]["value"], high["human_prompts"]["value"], high["commands_to_completion"]["value"]] == [4, 1, 10]


@needs_binary
def test_oracle_accounting_a_decline_costs_one_prompt_and_no_model_a_correction_runs_four_lenses_the_refuter_and_the_validator(oracle_runs):
    declined = oracle_runs["consent-declined-creates-no-review"]["metrics"]
    assert [declined["model_runs"]["value"], declined["human_prompts"]["value"]] == [0, 1]
    fix = oracle_runs["correction-then-validator-approves"]["metrics"]
    assert [fix["model_runs"]["value"], fix["human_prompts"]["value"], blocks_total(fix["blocks"]["value"])] == [6, 1, 0]


@needs_binary
def test_oracle_accounting_refusals_and_reminders_are_in_band_blocks_a_refused_hand_back_starts_no_reviewer(oracle_runs):
    noop = oracle_runs["correction-noop-refused"]["metrics"]
    assert [noop["blocks"]["value"]["in_band"], blocks_total(noop["blocks"]["value"]), noop["model_runs"]["value"]] == [1, 1, 5]
    stale = oracle_runs["binding-drift-after-consent-question"]["metrics"]
    assert [stale["blocks"]["value"]["in_band"], stale["model_runs"]["value"]] == [1, 0]
    stop = oracle_runs["stop-reminds-once-per-session-and-candidate"]["metrics"]
    assert [stop["blocks"]["value"]["in_band"], stop["commands_to_completion"]["value"]] == [3, 4]


@needs_binary
def test_gate_evidence_the_real_binary_reports_an_unmanaged_allow_for_a_push_and_a_pull_request_alike():
    probe = JourneyDef(id="oracle-gate-evidence", description="The binary's gate on a range the odd gate denies: it never decides, so both delivery checks come back as allow.", fixture={"change": "high", "placement": "committed", "origin": True, "rdd": "on"},
                       steps=[{"do": {"kind": "gateCheck", "command": "push"}, "expect": {"outcome": "allow", "gate": "allow"}}, {"do": {"kind": "gateCheck", "command": "prOpen"}, "expect": {"outcome": "allow", "gate": "allow"}}])
    row = run_journey(to_journey(probe, oracle_subject))
    assert row["status"] == "passed", row
    assert blocks_total(row["metrics"]["blocks"]["value"]) == 0


@needs_binary
def test_oracle_rows_form_a_valid_result_document_that_records_the_binary_version(oracle_runs):
    version = capture_oracle_version()
    res = build_result("oracle", list(oracle_runs.values()), oracle_binary_path(), version, "binary-only")
    assert validate_result(json.loads(json.dumps(res))) == []
    assert res["meta"]["subject"] == "oracle" and res["meta"]["binary"]["version"] == version
    unsupported = len([d for d in JOURNEY_DEFS if oracle_unsupported_reason(d) is not None])
    assert res["aggregate"]["counts"] == {"passed": len(JOURNEY_DEFS) - unsupported, "failed": 0, "unsupported": unsupported}


@needs_binary
def test_a_gate_that_reports_delivery_unmanaged_marks_the_row_not_comparable_rows_without_a_gate_check_carry_no_mark(oracle_runs):
    for id_ in ("gate-silent-with-rdd-off", "gate-push-allowed-for-medium-risk-range"):
        row = oracle_runs[id_]
        assert row["status"] == "passed" and len(row["not_comparable"]) == 1, id_
        assert "delivery=unmanaged" in row["not_comparable"][0] and re.search("near-zero|no win", row["not_comparable"][0])
    assert "not_comparable" not in oracle_runs["stop-silent-with-rdd-off"]
