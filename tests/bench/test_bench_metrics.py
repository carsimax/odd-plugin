"""Ports of metrics.spec.ts, schema.spec.ts, process.spec.ts, mcp-client.spec.ts and hookstart.spec.ts."""
import copy
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from bench.odd_bench import hookstart
from bench.odd_bench.mcp_client import McpProtocolError, mcp_operation
from bench.odd_bench.metrics import add_block, aggregate_metrics, blocks_total, empty_blocks, empty_metric_set, measured, median, percentile, proxy, summarize_latency, unobservable
from bench.odd_bench.process import Aborted, run_process
from bench.odd_bench.schema import RESULT_SCHEMA_ID, validate_result

ROOT = Path(__file__).resolve().parents[2]


# ---- metrics ----

def test_percentile_uses_nearest_rank_on_unsorted_input():
    xs = [20 - i for i in range(20)]
    assert percentile(xs, 95) == 19
    assert percentile(xs, 100) == 20
    assert percentile(xs, 50) == 10
    assert percentile([7], 95) == 7
    assert xs[:2] == [20, 19], "input is not mutated"


def test_percentile_and_median_reject_empty_input_and_bad_ranks():
    with pytest.raises(ValueError, match="empty"):
        percentile([], 50)
    with pytest.raises(ValueError, match="empty"):
        median([])
    with pytest.raises(ValueError, match="rank"):
        percentile([1], 0)
    with pytest.raises(ValueError, match="rank"):
        percentile([1], 101)
    with pytest.raises(ValueError, match="finite"):
        percentile([1, float("nan")], 50)


def test_median_averages_the_two_middle_samples_for_even_counts():
    assert median([4, 1, 3, 2]) == 2.5
    assert median([5, 1, 3]) == 3


def test_summarize_latency_reports_samples_median_and_p95_and_keeps_raw_samples():
    s = summarize_latency([10, 30, 20, 40])
    assert (s["samples"], s["median_ms"], s["p95_ms"], s["samples_ms"]) == (4, 25, 40, [10, 30, 20, 40])


def test_block_counts_by_design_is_a_reclassification_that_still_counts_in_the_total():
    b = empty_blocks()
    for c in ("out_of_band", "by_design", "dead_end"):
        add_block(b, c)
    assert blocks_total(b) == 3
    with pytest.raises(ValueError, match="unknown block class"):
        add_block(b, "nope")


def test_aggregate_sums_observable_values_and_keeps_the_weakest_derivation():
    a = empty_metric_set()
    a["human_prompts"], a["manual_tokens"], a["model_runs"] = measured(2), proxy(10, "bytes/4"), measured(1)
    a["blocks"] = {"value": {"self_recovered": 1, "in_band": 0, "out_of_band": 2, "by_design": 0, "dead_end": 0}, "derivation": "measured"}
    a["latency"]["mcp.review_status"] = summarize_latency([10, 20])
    b = empty_metric_set()
    b["human_prompts"], b["manual_tokens"], b["model_runs"] = measured(3), measured(5), unobservable("not visible")
    b["blocks"] = {"value": {"self_recovered": 0, "in_band": 1, "out_of_band": 0, "by_design": 1, "dead_end": 0}, "derivation": "measured"}
    b["latency"]["mcp.review_status"] = summarize_latency([30, 40])
    agg = aggregate_metrics([a, b])
    assert agg["human_prompts"] == {"value": 5, "derivation": "measured"}
    assert (agg["manual_tokens"]["value"], agg["manual_tokens"]["derivation"]) == (15, "proxy")
    assert agg["model_runs"]["value"] == 1, "unobservable rows add nothing"
    assert agg["model_runs"]["derivation"] == "unobservable"
    assert "1 of 2" in agg["model_runs"]["note"]
    assert agg["blocks"]["value"] == {"self_recovered": 1, "in_band": 1, "out_of_band": 2, "by_design": 1, "dead_end": 0}
    lat = agg["latency"]["mcp.review_status"]
    assert (lat["samples"], lat["median_ms"], lat["p95_ms"]) == (4, 25, 40)


def test_aggregate_of_all_unobservable_stays_null_of_nothing_is_an_empty_set():
    agg = aggregate_metrics([empty_metric_set(), empty_metric_set()])
    assert agg["human_prompts"]["value"] is None and agg["human_prompts"]["derivation"] == "unobservable"
    assert aggregate_metrics([])["human_prompts"]["value"] is None


# ---- schema ----

def sample_result():
    m = empty_metric_set()
    m["human_prompts"] = measured(1)
    return {
        "schema": RESULT_SCHEMA_ID,
        "meta": {"subject": "odd", "binary": {"path": "odd-claude mcp review", "version": "2.0.0"}, "node": "python 3.14.0", "os": {"platform": "darwin", "arch": "arm64", "release": "1"}, "commit": "abc", "started_at": "2026-01-01T00:00:00.000Z"},
        "journeys": [{"id": "j1", "status": "passed", "outcome": {"a": 1}, "metrics": m}, {"id": "j2", "status": "unsupported", "outcome": None, "metrics": None, "reason": "no such step"}],
        "aggregate": {"counts": {"passed": 1, "failed": 0, "unsupported": 1}, "metrics": aggregate_metrics([m])},
    }


def test_schema_id_is_versioned():
    assert RESULT_SCHEMA_ID == "odd-claude.bench-result/v1"


def test_a_well_formed_result_validates_and_survives_a_json_round_trip():
    assert validate_result(sample_result()) == []
    assert validate_result(json.loads(json.dumps(sample_result()))) == []


def test_rejects_wrong_schema_id_subject_status_and_missing_fields_with_precise_paths():
    r = sample_result()
    r["schema"] = "odd-claude.bench-result/v0"
    r["meta"]["subject"] = "other"
    r["journeys"][0]["status"] = "maybe"
    del r["meta"]["node"]
    errs = validate_result(r)
    assert "schema: expected odd-claude.bench-result/v1" in errs
    assert any(e.startswith("meta.subject:") for e in errs)
    assert any(e.startswith("journeys[0].status:") for e in errs)
    assert any(e.startswith("meta.node:") for e in errs)


def test_unobservable_dimensions_must_be_null_and_others_must_not_be():
    r = sample_result()
    r["journeys"][0]["metrics"]["model_runs"] = {"value": 3, "derivation": "unobservable"}
    r["journeys"][0]["metrics"]["git_subprocesses"] = {"value": None, "derivation": "measured"}
    errs = validate_result(r)
    assert any(e.startswith("journeys[0].metrics.model_runs:") for e in errs)
    assert any(e.startswith("journeys[0].metrics.git_subprocesses:") for e in errs)


def test_passed_rows_need_metrics_unsupported_rows_need_a_reason_and_counts_must_match():
    r = sample_result()
    r["journeys"][0]["metrics"] = None
    del r["journeys"][1]["reason"]
    r["aggregate"]["counts"]["passed"] = 5
    errs = validate_result(r)
    assert any(e.startswith("journeys[0].metrics:") for e in errs)
    assert any(e.startswith("journeys[1].reason:") for e in errs)
    assert any(e.startswith("aggregate.counts:") for e in errs)


def test_non_objects_and_non_finite_numbers_are_rejected():
    assert validate_result(None) == ["result: expected an object"]
    r = sample_result()
    r["journeys"][0]["metrics"]["latency"] = {"op": {"samples": 1, "median_ms": float("nan"), "p95_ms": 1}}
    assert any("median_ms" in e for e in validate_result(r))


def test_optional_repeats_divergence_and_not_comparable_are_validated_when_present():
    r = sample_result()
    r["meta"]["repeats"] = 3
    r["journeys"][0]["divergence"] = ["why"]
    r["journeys"][0]["not_comparable"] = ["the gate reported delivery=unmanaged"]
    assert validate_result(r) == []
    bad = copy.deepcopy(r)
    bad["meta"]["repeats"] = 0
    bad["journeys"][0]["divergence"] = ["", 1]
    bad["journeys"][0]["not_comparable"] = "unmanaged"
    errs = validate_result(bad)
    assert any(e.startswith("meta.repeats") for e in errs)
    assert any(e.startswith("journeys[0].divergence") for e in errs)
    assert any(e.startswith("journeys[0].not_comparable") for e in errs)
    for bad_marks in (["", 1], "unmanaged"):
        bad["journeys"][0]["not_comparable"] = bad_marks
        assert any(e.startswith("journeys[0].not_comparable") for e in validate_result(bad)), bad_marks


def test_unsupported_rows_need_explicit_null_metrics_and_outcome_and_the_aggregate_needs_metrics():
    r = sample_result()
    u = next(j for j in r["journeys"] if j["status"] == "unsupported")
    del u["metrics"], u["outcome"], r["aggregate"]["metrics"]
    errs = validate_result(r)
    i = r["journeys"].index(u)
    assert f"journeys[{i}].metrics: must be null for unsupported rows" in errs
    assert f"journeys[{i}].outcome: must be null for unsupported rows" in errs
    assert "aggregate.metrics: expected an object" in errs


def test_duplicate_journey_ids_are_rejected():
    r = sample_result()
    r["journeys"][1]["id"] = r["journeys"][0]["id"]
    assert any(e.startswith("journeys[1].id: duplicate") for e in validate_result(r))


# ---- process ----

def test_run_process_returns_exit_code_and_output_and_flags_a_deadline_kill():
    ok = run_process(sys.executable, ["-c", "import sys; sys.stdout.write('a'); sys.exit(3)"], deadline_ms=10_000)
    assert (ok.code, ok.stdout, ok.timed_out) == (3, "a", False)
    slow = run_process(sys.executable, ["-c", "import time; time.sleep(30)"], deadline_ms=200)
    assert slow.timed_out is True and slow.code is None


def test_a_set_cancel_event_kills_the_child_and_raises_instead_of_waiting_for_the_deadline():
    ev = threading.Event()
    threading.Timer(0.2, ev.set).start()
    t0 = time.perf_counter()
    with pytest.raises(Aborted, match="aborted"):
        run_process(sys.executable, ["-c", "import time; time.sleep(30)"], deadline_ms=60_000, cancel=ev)
    assert time.perf_counter() - t0 < 5
    with pytest.raises(Aborted, match="before it started"):
        run_process(sys.executable, ["-c", "0"], deadline_ms=5_000, cancel=ev)


# ---- mcp client ----

def server(tmp_path, body: str) -> list[str]:
    f = tmp_path / "server.py"
    f.write_text(body)
    return [sys.executable, str(f)]


def test_a_server_line_that_is_not_json_is_a_typed_protocol_failure_naming_the_line(tmp_path):
    srv = server(tmp_path, "import sys, time\nsys.stdout.write('this is not json\\n'); sys.stdout.flush(); time.sleep(10)\n")
    with pytest.raises(McpProtocolError, match="non-JSON line.*this is not json"):
        mcp_operation(srv, {"method": "tools/list"}, cwd=str(tmp_path), env={}, deadline_ms=10_000)


def test_a_well_behaved_server_resolves_with_the_tool_text_the_raw_result_and_the_elapsed_time(tmp_path):
    srv = server(tmp_path, '''import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m.get("id") == 1:
        print(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}), flush=True)
    if m.get("id") == 2:
        print(json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "hello"}], "isError": False}}), flush=True)
''')
    r = mcp_operation(srv, {"method": "tools/call", "params": {"name": "x", "arguments": {}}}, cwd=str(tmp_path), env={}, deadline_ms=10_000)
    assert (r.text, r.is_error) == ("hello", False)
    assert r.ms > 0


def test_a_cancelled_operation_kills_its_server_and_raises(tmp_path):
    srv = server(tmp_path, "import time\ntime.sleep(30)\n")
    ev = threading.Event()
    threading.Timer(0.2, ev.set).start()
    t0 = time.perf_counter()
    with pytest.raises(Aborted, match="aborted"):
        mcp_operation(srv, {"method": "tools/list"}, cwd=str(tmp_path), env={}, deadline_ms=60_000, cancel=ev)
    assert time.perf_counter() - t0 < 5


def test_a_server_that_misses_the_deadline_raises(tmp_path):
    srv = server(tmp_path, "import time\ntime.sleep(30)\n")
    with pytest.raises(TimeoutError, match="deadline exceeded"):
        mcp_operation(srv, {"method": "tools/list"}, cwd=str(tmp_path), env={}, deadline_ms=300)


# ---- hook startup (L8) ----

def test_event_cases_cover_the_six_measured_hook_cases_with_json_serializable_payloads():
    cases = hookstart.event_cases("/w")
    assert [c["event"] for c in cases] == ["PreToolUse", "PreToolUse", "Stop", "PostToolUse", "SessionStart", "UserPromptSubmit"]
    for c in cases:
        assert json.loads(json.dumps(c["payload"]))["cwd"] == "/w"


def test_parse_importtime_sums_self_time_and_counts_modules():
    err = "import time: self [us] | cumulative | imported package\nimport time:       100 |        100 |   _io\nimport time:      2000 |       2500 | odd_claude.review.runner\nimport time:       400 |       2900 | odd_claude.review\nnoise\n"
    p = hookstart.parse_importtime(err)
    assert p == {"import_ms": 2.5, "modules": 3, "review_modules": 2}
    assert hookstart.parse_importtime("nothing") is None


def test_render_table_prints_one_row_per_case_under_the_new_metric_names():
    row = {"label": "Stop", "event": "Stop", "interpreter_ms": 1, "hook_startup_ms": 2, "hook_import_ms": 3, "modules": 8, "review_modules": None, "runs": 1}
    table = hookstart.render_table([row])
    assert len(table.split("\n")) == 3
    assert "hook_startup_ms" in table and "hook_import_ms" in table
    assert "| Stop | 1.0 | 2.0 | 3.0 | 8 | n/a |" in table


@pytest.mark.parametrize("args", [["--runs"], ["--runs", "--out", "x.json"], ["--out"], ["--out", "--runs", "1"]])
def test_a_hooks_flag_missing_its_value_exits_2_with_a_message_instead_of_falling_back(args):
    r = subprocess.run([sys.executable, "-m", "bench", "hooks", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "needs a value" in r.stderr and r.stdout == ""


def test_hooks_measures_the_real_hook_startup_in_fresh_processes(tmp_path):
    out = tmp_path / "hooks.json"
    r = subprocess.run([sys.executable, "-m", "bench", "hooks", "--runs", "1", "--out", str(out)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert doc["schema"] == "odd-claude.bench-hooks/v2" and len(doc["rows"]) == 6
    for row in doc["rows"]:
        assert row["hook_startup_ms"] > 0 and row["interpreter_ms"] > 0 and row["modules"] > 1
    assert "hook_startup_ms" in r.stdout
