"""Ports of compare.spec.ts, report.spec.ts and cli.spec.ts, plus the committed-baseline parity checks."""
import json
import re
import subprocess
import sys
from pathlib import Path

from bench.odd_bench.cli import comparison_paths, declared_divergences, output_paths, parse_run, run_compare, tilde_path
from bench.odd_bench.compare import COMPARISON_SCHEMA_ID, DEFAULT_THRESHOLDS, compare_results, efficiency_verdict
from bench.odd_bench.metrics import empty_metric_set, measured, proxy, summarize_latency, unobservable
from bench.odd_bench.report import HOOK_STARTUP_METRIC, aggregate_repeats, build_result, render_report
from bench.odd_bench.schema import RESULT_SCHEMA_ID, validate_result

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "docs" / "bench" / "baseline-2026-11-21"


def result(subject, rows, version=None):
    return {"schema": RESULT_SCHEMA_ID, "meta": {"subject": subject, "binary": {"path": f"/x/{subject}", "version": version or ("2.0.0" if subject == "odd" else "4.6.0")}, "node": "python 3.14.0", "os": {"platform": "darwin", "arch": "arm64", "release": "27.2.0"}, "commit": "c", "started_at": "2026-01-01T00:00:00.000Z", "repeats": 3},
            "journeys": rows, "aggregate": {"counts": {"passed": len(rows), "failed": 0, "unsupported": 0}, "metrics": None}}


def row(id_, prompts, outcome=None, ms=None):
    m = empty_metric_set()
    m["human_prompts"] = unobservable("n/a") if prompts is None else measured(prompts)
    m["commands_to_completion"] = measured(10)
    if ms is not None:
        m["latency"]["journey.total"] = {"samples": 3, "median_ms": ms, "p95_ms": ms * 2}
    return {"id": id_, "status": "passed", "outcome": outcome if outcome is not None else {"ok": True}, "metrics": m}


def cmp1(odd, ora, t=None):
    return compare_results(result("odd", [odd]), result("oracle", [ora]), t)["journeys"][0]


def test_verdicts_equal_within_threshold_better_when_odd_is_lower_worse_when_higher():
    rep = compare_results(result("odd", [row("a", 1), row("b", 1), row("c", 5)]), result("oracle", [row("a", 1), row("b", 3), row("c", 2)]))
    assert rep["schema"] == COMPARISON_SCHEMA_ID
    v = {j["id"]: j["metrics"]["human_prompts"]["verdict"] for j in rep["journeys"]}
    assert v == {"a": "equal", "b": "better", "c": "worse"}


def test_default_thresholds_counts_are_exact_bytes_and_tokens_use_a_10_percent_tolerance():
    assert DEFAULT_THRESHOLDS["default"] == {"relative": 0, "absolute": 0}
    odd, ora = row("a", 1), row("a", 1)
    odd["metrics"]["commands_to_completion"], ora["metrics"]["commands_to_completion"] = measured(11), measured(10)
    odd["metrics"]["human_surface_bytes"], ora["metrics"]["human_surface_bytes"] = measured(1090), measured(1000)
    odd["metrics"]["manual_tokens"], ora["metrics"]["manual_tokens"] = measured(12), measured(10)
    j = cmp1(odd, ora)
    assert j["metrics"]["commands_to_completion"]["verdict"] == "worse"
    assert j["metrics"]["human_surface_bytes"]["verdict"] == "equal"
    assert j["metrics"]["manual_tokens"]["verdict"] == "worse"


def test_absolute_tolerance_boundary_inclusive_zero_against_zero_equal_zero_against_some_better():
    t = {"default": {"relative": 0, "absolute": 0}, "per_metric": {"commands_to_completion": {"relative": 0, "absolute": 2}}}

    def mk(o, r):
        a, b = row("a", 0), row("a", 0)
        a["metrics"]["commands_to_completion"], b["metrics"]["commands_to_completion"] = measured(o), measured(r)
        return cmp1(a, b, t)["metrics"]["commands_to_completion"]["verdict"]

    assert [mk(12, 10), mk(8, 10), mk(13, 10), mk(7, 10)] == ["equal", "equal", "worse", "better"]
    assert cmp1(row("a", 0), row("a", 0))["metrics"]["human_prompts"]["verdict"] == "equal"
    assert cmp1(row("a", 0), row("a", 3))["metrics"]["human_prompts"]["verdict"] == "better"
    assert cmp1(row("a", 3), row("a", 0))["metrics"]["human_prompts"]["verdict"] == "worse"


def test_relative_threshold_makes_near_values_equal():
    odd, ora = row("a", 1), row("a", 1)
    odd["metrics"]["human_surface_bytes"], ora["metrics"]["human_surface_bytes"] = measured(1050), measured(1000)
    loose = cmp1(odd, ora, {"default": {"relative": 0.1, "absolute": 0}, "per_metric": {}})
    strict = cmp1(odd, ora, {"default": {"relative": 0, "absolute": 0}, "per_metric": {}})
    assert loose["metrics"]["human_surface_bytes"]["verdict"] == "equal"
    assert strict["metrics"]["human_surface_bytes"]["verdict"] == "worse"


def test_unobservable_missing_and_unsupported_rows_are_not_comparable():
    unsup = {"id": "u", "status": "unsupported", "outcome": None, "metrics": None, "reason": "r"}
    rep = compare_results(result("odd", [row("a", 1), row("u", 1), row("only-odd", 1)]), result("oracle", [row("a", None), unsup]))
    by = {j["id"]: j for j in rep["journeys"]}
    assert by["a"]["metrics"]["human_prompts"]["verdict"] == "not_comparable"
    assert by["u"]["outcome"] == "not_comparable" and by["u"]["metrics"] == {}
    assert by["only-odd"]["outcome"] == "not_comparable"


def test_outcome_projections_compare_by_deep_equality_summary_counts_latency_is_odd_only():
    odd, ora = row("a", 1, {"gate": "deny"}), row("a", 1, {"gate": "allow"})
    odd["metrics"]["latency"]["op"] = summarize_latency([1, 2])
    rep = compare_results(result("odd", [odd]), result("oracle", [ora]))
    assert rep["journeys"][0]["outcome"] == "different"
    assert rep["journeys"][0]["latency"]["op"]["verdict"] == "not_comparable"
    assert rep["summary"]["outcome"]["different"] == 1


def test_blocks_compare_by_total_and_by_design_still_counts():
    odd, ora = row("a", 1), row("a", 1)
    odd["metrics"]["blocks"] = {"value": {"self_recovered": 0, "in_band": 1, "out_of_band": 0, "by_design": 0, "dead_end": 0}, "derivation": "measured"}
    ora["metrics"]["blocks"] = {"value": {"self_recovered": 0, "in_band": 0, "out_of_band": 0, "by_design": 1, "dead_end": 0}, "derivation": "measured"}
    assert cmp1(odd, ora)["metrics"]["blocks"] == {"odd": 1, "oracle": 1, "verdict": "equal"}
    assert cmp1(row("a", 1), ora)["metrics"]["blocks"]["verdict"] == "not_comparable"


def test_kinds_comparable_divergent_unsupported_and_missing():
    div = row("d", 1)
    div["divergence"] = ["a decline persists nothing"]
    unsup = {"id": "u", "status": "unsupported", "outcome": None, "metrics": None, "reason": "no deny in 4.6.0"}
    rep = compare_results(result("odd", [row("a", 1), row("d", 5), row("u", 1), row("m", 1)]), result("oracle", [row("a", 1), div, unsup]))
    k = {j["id"]: j for j in rep["journeys"]}
    assert [k[i]["kind"] for i in "adum" if i in k] == ["comparable", "divergent", "unsupported", "missing"]
    assert k["d"]["outcome"] == "not_comparable" and k["d"]["divergence"] == ["a decline persists nothing"]
    assert k["d"]["metrics"]["human_prompts"] == {"odd": 5, "oracle": 1, "verdict": "not_comparable"}
    assert k["u"]["reason"] == "no deny in 4.6.0"
    assert rep["summary"]["journeys"] == {"total": 4, "comparable": 1, "divergent": 1, "unsupported": 1, "missing": 1, "not_comparable": 0}
    assert rep["summary"]["per_metric"]["human_prompts"]["odd_total"] == 1


def test_per_metric_totals_sum_only_comparable_journeys_with_both_sides_observed():
    rep = compare_results(result("odd", [row("a", 1), row("b", 2), row("c", 9)]), result("oracle", [row("a", 2), row("b", 2), row("c", None)]))
    p = rep["summary"]["per_metric"]["human_prompts"]
    assert (p["verdicts"], p["odd_total"], p["oracle_total"]) == ({"equal": 1, "better": 1, "worse": 0, "not_comparable": 1}, 3, 4)


def test_latency_ratio_of_medians_with_tolerance_and_floor_p95_carried_odd_only_or_zero_oracle_not_comparable():
    def v(o, r, t=None):
        return cmp1(row_lat("a", o, o * 2), row_lat("a", r), t)["latency"]["journey.total"]

    def row_lat(id_, median, p95=None):
        x = row(id_, 1)
        x["metrics"]["latency"]["journey.total"] = {"samples": 3, "median_ms": median, "p95_ms": p95 if p95 is not None else median}
        return x

    assert v(1000, 1000)["verdict"] == "equal"
    assert v(1200, 1000)["verdict"] == "equal"
    assert v(1300, 1000)["verdict"] == "worse"
    assert v(700, 1000)["verdict"] == "better"
    assert v(810, 1000)["verdict"] == "equal"
    assert v(1300, 1000, {**DEFAULT_THRESHOLDS, "latency": {"tolerance": 0.5, "floor_ms": 0}})["verdict"] == "equal"
    assert v(2, 1)["verdict"] == "equal"
    assert v(1000, 0)["verdict"] == "not_comparable"
    lat = v(1300, 1000)
    assert (lat["ratio"], lat["odd"]["p95_ms"], lat["oracle"]["median_ms"]) == (1.3, 2600, 1000)
    only = row_lat("a", 10, 10)
    only["metrics"]["latency"]["mcp.x"] = only["metrics"]["latency"].pop("journey.total")
    j = cmp1(only, row_lat("a", 10))["latency"]["mcp.x"]
    assert j["verdict"] == "not_comparable" and "oracle" not in j


def test_summary_latency_median_of_per_journey_ratios_divergent_excluded():
    def lat(id_, ms, div=False):
        x = row(id_, 1, ms=ms)
        if div:
            x["divergence"] = ["d"]
        return x

    odd = [lat("a", 50), lat("b", 100), lat("c", 200), lat("d", 900)]
    ora = [lat("a", 100), lat("b", 100), lat("c", 100), lat("d", 100, True)]
    rep = compare_results(result("odd", odd), result("oracle", ora))
    assert (rep["summary"]["latency"]["median_ratio"], rep["summary"]["latency"]["compared"]) == (1, 3)
    assert rep["summary"]["latency"]["verdicts"] == {"equal": 1, "better": 1, "worse": 1, "not_comparable": 0}
    assert compare_results(result("odd", [row("a", 1)]), result("oracle", [row("a", 1)]))["summary"]["latency"]["median_ratio"] is None


def test_efficiency_verdict_per_dimension():
    odd, ora = [row("a", 1), row("b", 1)], [row("a", 1), row("b", 3)]
    odd[1]["metrics"]["model_runs"], ora[1]["metrics"]["model_runs"] = measured(5), measured(2)
    ev = efficiency_verdict(compare_results(result("odd", odd), result("oracle", ora)))
    d = {x["dimension"]: x for x in ev["dimensions"]}
    assert d["human_prompts"]["verdict"] == "at_least_as_efficient" and d["human_prompts"]["better"] == 1
    assert d["model_runs"]["verdict"] == "less_efficient" and d["model_runs"]["worse"] == 1
    assert d["git_subprocesses"]["verdict"] == "not_assessable" and d["latency"]["verdict"] == "not_assessable"
    assert ev["overall"] == "less_efficient"

    def lat(o):
        e = efficiency_verdict(compare_results(result("odd", [row("a", 1, ms=o)]), result("oracle", [row("a", 1, ms=100)])))
        return next(x for x in e["dimensions"] if x["dimension"] == "latency")["verdict"]

    assert (lat(110), lat(300)) == ("at_least_as_efficient", "less_efficient")


def test_a_not_comparable_row_is_excluded_from_every_verdict():
    def with_git(id_, git, ms, **extra):
        r = row(id_, 0)
        r["metrics"]["git_subprocesses"] = measured(git)
        r["metrics"]["latency"]["journey.total"] = summarize_latency([ms])
        return {**r, **extra}

    reason = "the gate reported delivery=unmanaged: it never decides, so near-zero cost is no win"
    rep = compare_results(result("odd", [with_git("same", 3, 100), with_git("gate-allow", 6, 200)]), result("oracle", [with_git("same", 3, 100), with_git("gate-allow", 3, 30, not_comparable=[reason])]))
    g = next(j for j in rep["journeys"] if j["id"] == "gate-allow")
    assert (g["kind"], g["outcome"], g["not_comparable"]) == ("not_comparable", "not_comparable", [reason])
    assert g["metrics"]["git_subprocesses"]["verdict"] == "not_comparable" and g["latency"]["journey.total"]["verdict"] == "not_comparable"
    assert rep["summary"]["journeys"] == {"total": 2, "comparable": 1, "divergent": 0, "unsupported": 0, "missing": 0, "not_comparable": 1}
    assert rep["summary"]["per_metric"]["git_subprocesses"]["verdicts"]["worse"] == 0 and rep["summary"]["latency"]["compared"] == 1
    assert efficiency_verdict(rep)["overall"] == "at_least_as_efficient"
    flagged = compare_results(result("odd", [with_git("gate-allow", 6, 200, not_comparable=[reason])]), result("oracle", [with_git("gate-allow", 3, 30)]))
    assert flagged["journeys"][0]["kind"] == "not_comparable"
    plain = compare_results(result("odd", [with_git("gate-allow", 6, 200)]), result("oracle", [with_git("gate-allow", 3, 30)]))
    assert plain["journeys"][0]["kind"] == "comparable" and plain["journeys"][0]["metrics"]["git_subprocesses"]["verdict"] == "worse"


# ---- report.md ----

def full_row(id_, prompts, ms=100):
    m = empty_metric_set()
    m["human_prompts"], m["manual_tokens"], m["commands_to_completion"], m["recovery_round_trips"] = measured(prompts), proxy(2), measured(4), measured(0)
    m["model_runs"], m["human_surface_bytes"], m["git_subprocesses"] = measured(0), measured(100), measured(1)
    m["blocks"] = {"value": {"self_recovered": 0, "in_band": 0, "out_of_band": 0, "by_design": 0, "dead_end": 0}, "derivation": "measured"}
    m["latency"]["journey.total"] = {"samples": 3, "median_ms": ms, "p95_ms": ms + 10}
    return {"id": id_, "status": "passed", "outcome": {"ok": True}, "metrics": m}


def sample_report():
    div = full_row("declined", 1)
    div["divergence"] = ["a decline persists nothing"]
    unsup = {"id": "push-denied", "status": "unsupported", "outcome": None, "metrics": None, "reason": "validate --gate is non-deciding in 4.6.0"}
    odd = result("odd", [full_row("alpha", 1), full_row("beta", 3), full_row("declined", 9), full_row("push-denied", 1)])
    return render_report(compare_results(odd, result("oracle", [full_row("alpha", 1), full_row("beta", 1), div, unsup])))


def test_report_has_the_documented_sections_in_order():
    md = sample_report()
    at = -1
    for h in ["# Efficiency report", "## Run", "## Summary", "## Efficiency verdict", "## Journeys", "## Unsupported journeys", "## Declared divergences", "## How to read"]:
        m = re.search(rf"^{re.escape(h)}(:.*)?$", md, re.M)
        assert m and m.start() > at, f"{h} missing or out of order"
        at = m.start()


def test_report_run_section_records_runtime_os_versions_and_repeats():
    md = sample_report()
    for needle in (r"runtime python 3\.14\.0", r"darwin arm64 27\.2\.0", r"odd[^\n]*2\.0\.0", r"oracle[^\n]*4\.6\.0", r"repeats: 3"):
        assert re.search(needle, md), needle


def test_report_journeys_unsupported_and_divergent_are_listed_apart():
    md = sample_report()
    assert re.search(r"### alpha[\s\S]*?\| human_prompts \| 1 \| 1 \| equal \|", md)
    assert re.search(r"### beta[\s\S]*?\| human_prompts \| 3 \| 1 \| worse \|", md)
    unsup = md[md.index("## Unsupported journeys"):md.index("## Declared divergences")]
    assert "push-denied" in unsup and "non-deciding" in unsup
    divs = md[md.index("## Declared divergences"):md.index("## How to read")]
    assert "declined" in divs and "a decline persists nothing" in divs and "never counted as wins or losses" in divs
    journeys = md[md.index("## Journeys"):md.index("## Unsupported journeys")]
    assert "### push-denied" not in journeys and "### declined" not in journeys


def test_report_summary_counts_and_latency_median_ratio_and_p95():
    md = sample_report()
    assert "comparable: 2 of 4" in md and "divergent: 1" in md and "unsupported: 1" in md
    assert "| human_prompts | 1 | 0 | 1 | 0 | 4 | 2 |" in md
    assert "median ratio 1.00" in md and "p95" in md


def test_report_efficiency_verdict_and_caveats():
    md = sample_report()
    v = md[md.index("## Efficiency verdict"):md.index("## Journeys")]
    for needle in (r"human_prompts[^\n]*less_efficient", r"commands_to_completion[^\n]*at_least_as_efficient", "Overall: ", "cost forecast", "two commands", "git_subprocesses", r"4\.6\.0"):
        assert re.search(needle, v), needle


def test_report_names_the_hook_startup_metric_and_marks_the_node_era_figures_not_comparable():
    md = sample_report()
    assert f"`{HOOK_STARTUP_METRIC}`" in md and "python -m bench hooks" in md and "not comparable" in md


def test_a_fully_equal_run_reads_as_at_least_as_efficient_overall():
    md = render_report(compare_results(result("odd", [full_row("a", 1)]), result("oracle", [full_row("a", 1)])))
    assert "Overall: odd-claude is at least as efficient" in md


def test_pipes_in_reasons_are_escaped_so_tables_stay_intact():
    unsup = {"id": "u", "status": "unsupported", "outcome": None, "metrics": None, "reason": "a | b"}
    assert "a \\| b" in render_report(compare_results(result("odd", [full_row("u", 1)]), result("oracle", [unsup])))


def test_not_comparable_journeys_get_their_own_section_with_the_reason():
    nc = full_row("gate-allow", 1)
    nc["not_comparable"] = ["the gate reported delivery=unmanaged | never decides"]
    md = render_report(compare_results(result("odd", [full_row("alpha", 1), full_row("gate-allow", 1)]), result("oracle", [full_row("alpha", 1), nc])))
    assert "comparable: 1 of 2; divergent: 0; unsupported: 0; not comparable: 1; missing: 0" in md
    at = -1
    for h in ["## Journeys", "## Not comparable journeys", "## Unsupported journeys"]:
        i = md.find(f"\n{h}\n")
        assert i > at, h
        at = i
    sec = md[md.index("## Not comparable journeys"):md.index("## Unsupported journeys")]
    assert "gate-allow" in sec and "delivery=unmanaged \\| never decides" in sec and re.search("[Nn]ever counted as wins or losses", sec)
    assert "### gate-allow" not in md[md.index("## Journeys"):md.index("## Not comparable journeys")]
    assert "excluded from every verdict above" in md


# ---- K repeats ----

def run(samples, **over):
    r = full_row("j", 1)
    r["metrics"]["latency"] = {op: summarize_latency(xs) for op, xs in samples.items()}
    return {**r, **over}


def test_aggregate_repeats_pools_samples_and_records_the_median_of_per_run_totals_as_journey_total():
    agg = aggregate_repeats([run({"cli.a": [10, 20]}), run({"cli.a": [30, 40]}), run({"cli.a": [100, 200]})])
    lat = agg["metrics"]["latency"]
    assert agg["status"] == "passed" and (lat["cli.a"]["samples"], lat["cli.a"]["median_ms"]) == (6, 35)
    assert (lat["journey.total"]["median_ms"], lat["journey.total"]["p95_ms"], lat["journey.total"]["samples"]) == (70, 300, 3)
    assert validate_result(build_result("odd", [agg], "x", "y", "z", repeats=3)) == []


def test_aggregate_repeats_single_run_gets_journey_total_and_keeps_friction():
    one = aggregate_repeats([run({"mcp.x": [5, 7]})])
    assert one["metrics"]["latency"]["journey.total"]["median_ms"] == 12 and one["metrics"]["human_prompts"]["value"] == 1


def test_aggregate_repeats_fails_unstable_friction_or_a_failed_repeat():
    b = run({"cli.a": [1]})
    b["metrics"]["commands_to_completion"] = measured(9)
    unstable = aggregate_repeats([run({"cli.a": [1]}), b])
    assert unstable["status"] == "failed" and "unstable across repeats: commands_to_completion" in unstable["reason"]
    failed = aggregate_repeats([run({"cli.a": [1]}), run({"cli.a": [1]}, status="failed", reason="boom")])
    assert failed["status"] == "failed" and "boom" in failed["reason"]


def test_aggregate_repeats_passes_unsupported_through_and_keeps_not_comparable_marks():
    u = {"id": "u", "status": "unsupported", "outcome": None, "metrics": None, "reason": "r", "ref_id": "up"}
    assert aggregate_repeats([u, u]) == u
    a, b = run({"cli.a": [1]}, not_comparable=["unmanaged"]), run({"cli.a": [1]}, not_comparable=["unmanaged"])
    assert aggregate_repeats([a, b])["not_comparable"] == ["unmanaged"]
    assert "not_comparable" not in aggregate_repeats([run({"cli.a": [1]})])


def test_unobservable_dimensions_that_agree_across_repeats_stay_unobservable():
    a, b = run({"cli.a": [1]}), run({"cli.a": [1]})
    a["metrics"]["git_subprocesses"] = b["metrics"]["git_subprocesses"] = unobservable("n/a")
    assert aggregate_repeats([a, b])["metrics"]["git_subprocesses"]["value"] is None


def test_build_result_records_repeats_when_given_and_the_python_runtime_under_meta_node():
    assert build_result("odd", [], "x", "y", "z", repeats=3)["meta"]["repeats"] == 3
    r = build_result("odd", [], "x", "y", "z")
    assert "repeats" not in r["meta"] and r["meta"]["node"].startswith("python ")
    assert validate_result(r) == []


# ---- cli ----

def test_parse_run_repeat_and_subject_with_the_previous_shape_untouched_when_absent():
    assert parse_run(["--out", "r.json"]) == {"out": "r.json", "only": [], "subject": "odd"}
    assert parse_run(["--out", "d", "--repeat", "5"])["repeat"] == 5
    for bad in ["0", "x", "1.5", "99", ""]:
        assert "--repeat must be an integer from 1 to 20" in parse_run(["--out", "d", "--repeat", bad])["error"]
    assert "usage: python -m bench run --out" in parse_run(["--subject", "both"])["error"]
    assert "--subject must be odd, oracle or both" in parse_run(["--out", "d", "--subject", "x"])["error"]
    assert parse_run(["--out", "d", "--journey", "a", "--journey", "b"])["only"] == ["a", "b"]
    assert parse_run(["--out", "d", "--nope"])["error"] == "unknown argument: --nope"


def test_output_and_comparison_paths_a_directory_or_name_json():
    assert comparison_paths("/t/out") == {"comparison": "/t/out/comparison.json", "report": "/t/out/report.md"}
    assert comparison_paths("/t/r.json") == {"comparison": "/t/r.comparison.json", "report": "/t/r.report.md"}
    assert output_paths("/t/out", "both") == {"odd": "/t/out/odd.json", "oracle": "/t/out/oracle.json"}
    assert output_paths("/t/r.json", "both") == {"odd": "/t/r.odd.json", "oracle": "/t/r.oracle.json"}
    assert output_paths("/t/r.json", "odd") == {"odd": "/t/r.json"}


def test_declared_divergences_list_the_oracle_divergences_by_journey_id_and_the_rdd_default_is_none_since_both_are_on():
    d = declared_divergences()
    assert any("decline persists nothing" in t for t in d["consent-declined-creates-no-review"])
    assert "duplicate-start-guard-during-correction" in d and "binding-drift-mid-run" in d
    assert not any("RDD" in t for v in d.values() for t in v)
    assert "consent-never-answered-implicitly" not in d and "high-risk-four-lens-group" not in d
    assert "gate-push-denied-unreviewed-high-risk" not in d


def test_tilde_path_shows_a_path_under_home_as_tilde_so_recorded_metadata_names_no_user():
    home = str(Path.home())
    assert tilde_path(f"{home}/.local/share/x") == "~/.local/share/x" and tilde_path(home) == "~"
    assert tilde_path("/opt/other/bin") == "/opt/other/bin" and tilde_path(f"{home}-sibling/x") == f"{home}-sibling/x"


def fixture_result(subject, rows):
    r = result(subject, rows)
    r["meta"]["repeats"] = 1
    return r


def simple_row(id_, prompts):
    m = empty_metric_set()
    m["human_prompts"] = measured(prompts)
    return {"id": id_, "status": "passed", "outcome": {"ok": 1}, "metrics": m}


def test_compare_rebuilds_comparison_json_and_report_md_from_saved_results_without_running_anything(tmp_path):
    o, r, out = tmp_path / "odd.json", tmp_path / "oracle.json", tmp_path / "out"
    o.write_text(json.dumps(fixture_result("odd", [simple_row("a", 1), simple_row("b", 2)])))
    r.write_text(json.dumps(fixture_result("oracle", [simple_row("a", 1), simple_row("b", 1)])))
    res = run_compare(str(o), str(r), str(out))
    assert res["code"] == 0
    cmp = json.loads((out / "comparison.json").read_text())
    assert cmp["schema"] == COMPARISON_SCHEMA_ID
    assert next(j for j in cmp["journeys"] if j["id"] == "b")["metrics"]["human_prompts"]["verdict"] == "worse"
    md = (out / "report.md").read_text()
    assert "## Efficiency verdict" in md and md == res["report"]
    dry = run_compare(str(o), str(r))
    assert dry["code"] == 0 and "# Efficiency report" in dry["report"]


def test_compare_rejects_unreadable_invalid_or_swapped_inputs_with_exit_2_and_writes_nothing(tmp_path):
    o, r, bad, out = tmp_path / "odd.json", tmp_path / "oracle.json", tmp_path / "bad.json", tmp_path / "out"
    o.write_text(json.dumps(fixture_result("odd", [simple_row("a", 1)])))
    r.write_text(json.dumps(fixture_result("oracle", [simple_row("a", 1)])))
    bad.write_text(json.dumps({"schema": "nope"}))
    missing = run_compare(str(tmp_path / "nope.json"), str(r), str(out))
    assert missing["code"] == 2 and "cannot read" in missing["error"]
    invalid = run_compare(str(bad), str(r), str(out))
    assert invalid["code"] == 2 and "invalid result" in invalid["error"]
    swapped = run_compare(str(r), str(o), str(out))
    assert swapped["code"] == 2 and "expected the odd result first" in swapped["error"]
    assert not out.exists()
    proc = subprocess.run([sys.executable, "-m", "bench", "compare", str(bad), str(r)], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2 and "invalid result" in proc.stderr and proc.stdout == ""


# ---- committed baselines (S4 schema preservation) ----

def test_the_committed_baselines_validate_and_compare_to_the_committed_comparison_field_for_field():
    odd, oracle = json.loads((BASELINE / "odd.json").read_text()), json.loads((BASELINE / "oracle.json").read_text())
    assert validate_result(odd) == [] and validate_result(oracle) == []
    assert compare_results(odd, oracle) == json.loads((BASELINE / "comparison.json").read_text())


def test_the_compare_command_exits_0_on_the_committed_baselines_and_writes_a_valid_comparison(tmp_path):
    proc = subprocess.run([sys.executable, "-m", "bench", "compare", str(BASELINE / "odd.json"), str(BASELINE / "oracle.json"), "--out", str(tmp_path)], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    cmp = json.loads((tmp_path / "comparison.json").read_text())
    assert cmp["schema"] == "odd-claude.bench-comparison/v1" and cmp == json.loads((BASELINE / "comparison.json").read_text())
    assert HOOK_STARTUP_METRIC in (tmp_path / "report.md").read_text()


def test_compare_rejects_two_odd_results_naming_the_second_file(tmp_path):
    odd = BASELINE / "odd.json"
    res = run_compare(str(odd), str(odd), str(tmp_path / "o"))
    assert res["code"] == 2 and "expected the oracle result second" in res["error"] and not (tmp_path / "o").exists()
