"""Port of journeys.spec.ts and odd.spec.ts: the 23 journeys against the odd subject (real `odd-claude` hooks, MCP server and review-mode CLI as
processes, fake `claude`), each journey's normalized projection, friction accounting per journey class, fixtures and isolation."""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from bench.odd_bench.journey import STEP_KINDS, expected_projection, run_journey, to_journey
from bench.odd_bench.journeys import JOURNEY_DEFS
from bench.odd_bench.journeys.fixtures import CHANGE, apply_edit, apply_fixture, edited_file
from bench.odd_bench.metrics import blocks_total
from bench.odd_bench.process import ProcessResult
from bench.odd_bench.report import build_result
from bench.odd_bench.sandbox import create_sandbox
from bench.odd_bench.schema import validate_result
from bench.odd_bench.subjects.odd import delivery_command, hook_failure, odd_subject, parse_invocation

ROOT = Path(__file__).resolve().parents[2]
BY_ID = {d.id: d for d in JOURNEY_DEFS}


@pytest.fixture(scope="session")
def runs():
    """One run per journey, shared by the projection test and the accounting tests (a journey takes seconds: real processes)."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(zip(BY_ID, pool.map(lambda d: run_journey(to_journey(d, odd_subject)), JOURNEY_DEFS), strict=True))


def test_the_catalog_ports_23_journeys_with_unique_ids_neutral_vocabulary_and_upstream_ids_only_as_references():
    assert len(JOURNEY_DEFS) == 23
    assert len(BY_ID) == len(JOURNEY_DEFS)
    for d in JOURNEY_DEFS:
        assert re.fullmatch(r"[a-z0-9-]+", d.id)
        assert len(d.description) > 20 and len(d.steps) >= 1, d.id
        if d.ref_id is not None:
            assert re.fullmatch(r"j\d+-[a-z0-9-]+", d.ref_id), d.id
        for s in d.steps:
            assert s["do"]["kind"] in STEP_KINDS, f"{d.id}: {s['do']['kind']}"
        # subject-neutral: no odd tool, hook or file name leaks into the definition
        assert not re.search(r"review_(assess|inspect|start|status|answer|capture|acknowledge|complete|run)\b|mcp|PreToolUse|dist/|\.js\"", json.dumps([d.steps, d.fixture])), f"{d.id} names a subject-specific surface"
    covered = {s["do"]["kind"] for d in JOURNEY_DEFS for s in d.steps}
    for k in (k for k in STEP_KINDS if k != "commit"):
        assert k in covered, f"no journey uses {k}"


def test_the_journeys_cover_every_scenario_of_the_brief():
    for id_ in [
        "low-risk-closes-with-zero-lenses", "medium-risk-one-lens-consent-capture-ack", "high-risk-four-lens-group", "consent-declined-creates-no-review",
        "correction-then-validator-approves", "correction-noop-refused", "gate-push-denied-unreviewed-high-risk", "gate-push-allowed-after-receipt",
        "gate-push-allowed-when-declined", "gate-silent-with-rdd-off", "gate-pr-open-denied-unreviewed", "gate-pr-open-allowed-after-receipt",
        "stop-reminds-once-per-session-and-candidate", "stop-silent-with-rdd-off", "workspace-review-does-not-authorize-committed-range",
        "binding-drift-mid-run", "consent-never-answered-implicitly", "resume-after-consent", "duplicate-start-guard-during-correction",
    ]:
        assert id_ in BY_ID, f"missing {id_}"


@pytest.mark.parametrize("id_", list(BY_ID))
def test_odd_runs_journey_and_its_normalized_projection_is_the_expected_one(runs, id_):
    d, row = BY_ID[id_], runs[id_]
    assert row["status"] == "passed", row
    assert row["outcome"] == expected_projection(d)
    assert row.get("ref_id") == d.ref_id
    m = row["metrics"]
    assert m["commands_to_completion"]["value"] >= 1
    ops = list(m["latency"])
    if any(o.startswith("mcp.") for o in ops):
        assert m["human_surface_bytes"]["value"] > 0, "what the agent was shown is counted"
    assert ops and all(re.match(r"^(mcp|hook)\.", o) for o in ops), f"latency per operation: {ops}"
    for o in ops:
        s = m["latency"][o]
        assert s["samples"] >= 1 and s["median_ms"] > 0 and s["p95_ms"] >= s["median_ms"], o


def test_every_journey_row_and_the_aggregate_form_a_valid_result_document(runs):
    res = build_result("odd", list(runs.values()), "x", "y", "z")
    assert validate_result(json.loads(json.dumps(res))) == []
    assert res["aggregate"]["counts"] == {"passed": len(JOURNEY_DEFS), "failed": 0, "unsupported": 0}


# ---- friction accounting per journey class (hand-counted from the steps) ----

def test_accounting_a_low_risk_review_runs_no_model_asks_no_human_and_takes_assess_start_and_acknowledge(runs):
    m = runs["low-risk-closes-with-zero-lenses"]["metrics"]
    assert [m["model_runs"]["value"], m["human_prompts"]["value"], m["manual_tokens"]["value"], m["commands_to_completion"]["value"]] == [0, 0, 0, 3]
    assert blocks_total(m["blocks"]["value"]) == 0 and m["git_subprocesses"]["value"] >= 1


def test_accounting_medium_costs_one_reviewer_run_and_two_human_prompts_consent_and_cost_forecast(runs):
    m = runs["medium-risk-one-lens-consent-capture-ack"]["metrics"]
    # assess, start, answer, status, forecast, capture, acknowledge
    assert [m["model_runs"]["value"], m["human_prompts"]["value"], m["commands_to_completion"]["value"]] == [1, 2, 7]
    assert m["manual_tokens"]["derivation"] == "proxy"
    assert m["manual_tokens"]["value"] == -(-(len(b"yes, review this change") + len(b"yes, run the reviewers")) // 4)
    assert blocks_total(m["blocks"]["value"]) == 0


def test_accounting_high_costs_four_reviewer_runs_a_declined_review_costs_none(runs):
    assert runs["high-risk-four-lens-group"]["metrics"]["model_runs"]["value"] == 4
    assert runs["explicit-lens-selection-narrows-review"]["metrics"]["model_runs"]["value"] == 2
    declined = runs["consent-declined-creates-no-review"]["metrics"]
    assert [declined["model_runs"]["value"], declined["human_prompts"]["value"]] == [0, 1]


def test_accounting_the_correction_loop_is_four_lenses_plus_one_validator_and_three_human_prompts_and_nothing_is_blocked(runs):
    m = runs["correction-then-validator-approves"]["metrics"]
    assert [m["model_runs"]["value"], m["human_prompts"]["value"]] == [5, 3]
    assert blocks_total(m["blocks"]["value"]) == 0


def test_accounting_refusals_are_in_band_blocks_that_carry_their_way_forward_and_nothing_refused_starts_a_reviewer(runs):
    def pick(id_):
        m = runs[id_]["metrics"]
        return [m["blocks"]["value"]["in_band"], m["model_runs"]["value"]]

    noop = runs["correction-noop-refused"]["metrics"]
    assert [noop["blocks"]["value"]["in_band"], blocks_total(noop["blocks"]["value"]), noop["model_runs"]["value"]] == [1, 1, 4]
    assert pick("duplicate-start-guard-during-correction") == [1, 4]
    assert pick("binding-drift-mid-run") == [1, 0]
    assert pick("binding-drift-after-consent-question") == [1, 0]


def test_accounting_the_delivery_hook_never_blocks_one_hook_command_and_no_block_with_rdd_on_or_off_before_or_after_a_receipt(runs):
    un = runs["gate-push-denied-unreviewed-high-risk"]["metrics"]
    assert [un["commands_to_completion"]["value"], blocks_total(un["blocks"]["value"]), un["model_runs"]["value"], un["human_prompts"]["value"]] == [1, 0, 0, 0]
    assert list(un["latency"]) == ["hook.pre_tool_use"]
    off = runs["gate-silent-with-rdd-off"]["metrics"]
    assert [off["commands_to_completion"]["value"], blocks_total(off["blocks"]["value"])] == [1, 0]
    after = runs["gate-push-allowed-after-receipt"]["metrics"]
    assert blocks_total(after["blocks"]["value"]) == 0, "neither the unreviewed push nor the one after the receipt is blocked"
    assert after["recovery_round_trips"]["value"] == 0


def test_accounting_each_stop_reminder_is_an_in_band_block_a_silent_stop_is_not(runs):
    m = runs["stop-reminds-once-per-session-and-candidate"]["metrics"]
    assert m["blocks"]["value"]["in_band"] == 3
    assert m["commands_to_completion"]["value"] == 4, "four Stop events; the edit between them is not a product command"
    assert blocks_total(runs["stop-silent-with-rdd-off"]["metrics"]["blocks"]["value"]) == 0


def test_fixtures_each_tier_writes_its_own_file_staged_committed_placement_leaves_a_clean_tree_edits_change_the_candidate():
    for tier in ("low", "medium", "high"):
        sb = create_sandbox()
        try:
            apply_fixture(sb, {"change": tier})
            assert re.match(r"^[AM]  ", sb.git(["status", "--short"])), tier  # staged (a new file, or the README of the initial commit)
            assert (Path(sb.repo) / CHANGE[tier]["path"]).read_text() == CHANGE[tier]["content"]
        finally:
            sb.cleanup()
    sb = create_sandbox(origin=True)
    try:
        apply_fixture(sb, {"change": "high", "placement": "committed", "origin": True})
        assert sb.git(["status", "--short"]).strip() == ""
        assert sb.git(["rev-list", "--count", "origin/main..HEAD"]).strip() == "1"
        before = (Path(sb.repo) / CHANGE["high"]["path"]).read_text()
        apply_edit(sb, {"change": "high"}, "noop")
        assert (Path(sb.repo) / CHANGE["high"]["path"]).read_text() == before
        apply_edit(sb, {"change": "high"}, "fix")
        assert "corrected" in (Path(sb.repo) / CHANGE["high"]["path"]).read_text()
        assert edited_file({"change": "high", "extraWorkspace": True})["path"] == "src/auth/session.ts"
        with pytest.raises(ValueError, match="no change to edit"):
            edited_file({"change": "none"})
    finally:
        sb.cleanup()


def test_isolation_a_fresh_journey_run_leaves_no_sandbox_directory_behind_in_the_session_tmpdir(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    tempfile.tempdir = None
    try:
        row = run_journey(to_journey(BY_ID["low-risk-closes-with-zero-lenses"], odd_subject))
    finally:
        tempfile.tempdir = None
    assert row["status"] == "passed" and [p.name for p in tmp_path.iterdir() if p.name.startswith("odd-bench-")] == []


def test_isolation_a_journey_run_reads_and_writes_only_its_sandbox_the_callers_home_and_odd_state_are_untouched(tmp_path, monkeypatch):
    """The caller's HOME is a scratch tree holding a would-be ~/.claude and ~/.odd-claude: a journey that writes mode and review state must leave it byte-identical."""
    home = tmp_path / "caller-home"
    for d in (".claude", ".odd-claude/data", ".local/bin"):
        (home / d).mkdir(parents=True)
        (home / d / "sentinel.txt").write_text("untouched")
    for k in ("HOME", "ODD_CLAUDE_HOME", "ODD_CLAUDE_DATA", "CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.setenv(k, str(home / (".claude" if k == "CLAUDE_CONFIG_DIR" else ".odd-claude/data" if k.endswith("DATA") else ".odd-claude" if k == "ODD_CLAUDE_HOME" else "")))

    def snapshot():
        return sorted((str(f.relative_to(home)), f.stat().st_mtime_ns, f.read_bytes()) for f in home.rglob("*") if f.is_file())

    before = snapshot()
    for id_ in ("rdd-mode-global-and-clone-scopes", "stop-reminds-once-per-session-and-candidate"):
        assert run_journey(to_journey(BY_ID[id_], odd_subject))["status"] == "passed"
    assert snapshot() == before


# ---- odd subject helpers ----

def test_an_invocation_string_becomes_the_tools_own_snake_case_arguments_with_shell_quoting_undone():
    p = parse_invocation("review_answer_consent --lineage-id 'abc def' --answer granted --note it\\'s")
    assert p["tool"] == "review_answer_consent"
    assert p["args"] == {"lineage_id": "abc def", "answer": "granted", "note": "it's"}


def test_delivery_commands_are_plain_data_assembled_from_fragments_they_name_the_delivery_the_gate_must_recognize():
    assert delivery_command("push") == "git push origin main"
    assert delivery_command("prOpen") == "gh pr create --base main --fill"


def test_no_bench_source_holds_a_delivery_command_as_one_literal_and_none_executes_one_through_a_shell():
    for f in (ROOT / "bench" / "odd_bench").rglob("*.py"):
        if f.name == "hookstart.py":  # its hook payloads are measurement data handed to the hook on stdin, never executed
            continue
        text = f.read_text()
        assert not re.search(r"""["'](git push|gh pr create)""", text), f
        assert not re.search(r"shell\s*=\s*True|os\.system\(", text), f


def test_hook_failure_a_clean_exit_is_fine_a_crash_a_timeout_or_a_kill_is_named():
    assert hook_failure("Stop", ProcessResult(0, "", "", False, 1)) is None
    assert hook_failure("Stop", ProcessResult(3, "", "", False, 1)) == "Stop hook exited with code 3"
    assert hook_failure("Stop", ProcessResult(None, "", "", True, 1)) == "Stop hook timed out"
    assert hook_failure("Stop", ProcessResult(None, "", "", False, 1)) == "Stop hook was killed"


def test_a_hook_that_crashes_or_is_missing_fails_the_journey_it_never_counts_as_allow_or_silent():
    from bench.odd_bench.journey import OddCommands

    broken = OddCommands(server=[sys.executable, "-c", "0"], hook=[sys.executable, "-c", "import sys; sys.exit(3)"], review_mode=[sys.executable, "-m", "odd_claude.cli.main", "review-mode"])
    row = run_journey(to_journey(BY_ID["gate-silent-with-rdd-off"], odd_subject), broken)
    assert row["status"] == "failed" and "exited with code 3" in row["reason"]


def test_the_guard_ask_on_a_push_is_a_separate_mechanism_the_gate_journeys_allow_it_and_an_unconfigured_push_asks_visibly():
    sb = create_sandbox()
    try:
        payload = json.dumps({"hook_event_name": "PreToolUse", "cwd": sb.repo, "session_id": "s", "tool_name": "Bash", "tool_input": {"command": delivery_command("push")}})
        r = subprocess.run([sys.executable, "-m", "odd_claude.cli.main", "hook", "PreToolUse"], input=payload, env=sb.env, cwd=sb.repo, capture_output=True, text=True, check=False)
        assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"
    finally:
        sb.cleanup()
