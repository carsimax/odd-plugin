"""Ports of sandbox.spec.ts and journey.spec.ts."""
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from bench.odd_bench.journey import Journey, JourneyDef, Observation, Step, UnsupportedError, expected_projection, odd_commands, run_journey, to_journey
from bench.odd_bench.process import run_process
from bench.odd_bench.report import build_result
from bench.odd_bench.sandbox import create_sandbox
from bench.odd_bench.schema import validate_result


def run_in(sb, command, args, **kw):
    return run_process(command, args, cwd=sb.repo, env=sb.env, deadline_ms=10_000, **kw)


def test_sandbox_has_its_own_home_a_git_repo_with_one_commit_and_cleans_up():
    sb = create_sandbox()
    try:
        assert os.path.exists(sb.home) and os.path.exists(sb.repo)
        assert sb.home != os.environ.get("HOME")
        assert "bench: initial" in sb.git(["log", "--oneline"])
        assert sb.env["HOME"] == sb.home
    finally:
        sb.cleanup()
    assert not os.path.exists(sb.root)


def test_optional_bare_origin_is_wired_as_the_repos_origin():
    sb = create_sandbox(origin=True)
    try:
        assert sb.origin and os.path.exists(sb.origin)
        assert sb.git(["remote", "get-url", "origin"]).strip() == sb.origin
    finally:
        sb.cleanup()


def test_git_shim_counts_every_forwarded_invocation_and_keeps_real_git_behaviour():
    sb = create_sandbox()
    try:
        assert sb.count_git() == 0, "setup git calls are not counted"
        a = run_in(sb, "git", ["rev-parse", "--is-inside-work-tree"])
        b = run_in(sb, "git", ["status", "--short"])
        assert a.stdout.strip() == "true" and a.code == 0 and b.code == 0
        assert sb.count_git() == 2
        assert run_in(sb, "git", ["no-such-subcommand"]).code != 0, "exit code is forwarded"
        assert sb.count_git() == 3, "failed invocations count too"
    finally:
        sb.cleanup()


def test_fake_claude_shim_counts_model_runs_prints_canned_output_and_never_runs_a_model():
    sb = create_sandbox()
    try:
        r = run_in(sb, "claude", ["-p", "hi"])
        assert r.code == 0 and "odd-bench fake claude" in r.stdout
        assert sb.count_model_runs() == 1
    finally:
        sb.cleanup()


def test_sandbox_env_is_built_from_scratch_inside_the_sandbox_and_no_parent_credential_leaks(monkeypatch):
    for k, v in {"ANTHROPIC_API_KEY": "dummy-not-a-secret", "CLAUDE_CODE_OAUTH_TOKEN": "dummy", "AWS_PROFILE": "dummy", "CLAUDE_PLUGIN_DATA": "/nonexistent/real-data", "ODD_CLAUDE_DATA": "/nonexistent/real-data", "XDG_CONFIG_HOME": "/nonexistent/xdg"}.items():
        monkeypatch.setenv(k, v)
    sb = create_sandbox()
    try:
        for k in ("HOME", "ODD_CLAUDE_DATA", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "GIT_CONFIG_GLOBAL"):
            assert sb.env[k].startswith(sb.root + "/"), f"{k}={sb.env[k]} is inside the sandbox"
        assert sb.data_dir == sb.env["ODD_CLAUDE_DATA"]
        for k in ("ODD_CLAUDE_DATA", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            assert os.path.exists(sb.env[k]), k
        assert [k for k in sb.env if re.match(r"^(ANTHROPIC_|AWS_|CLAUDE_CODE)", k)] == []
        seen = run_in(sb, sys.executable, ["-c", "import json, os; print(json.dumps(dict(os.environ)))"]).stdout
        import json

        child = json.loads(seen)
        assert not {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_PROFILE", "CLAUDE_PLUGIN_DATA"} & set(child)
        assert child["ODD_CLAUDE_DATA"] == sb.data_dir, "the parent's real data dir is replaced, not inherited"
        assert child["PATH"].startswith(sb.root + "/bin:"), "the fake claude and the git shim come first on PATH"
    finally:
        sb.cleanup()


def reviewer_prompt(role, lens, binding):
    return "\n\n".join([
        f"ODD reviewer task. Role: {role}{f', lens: {lens}' if lens else ''}.",
        f"Echo these fields verbatim in the result: {__import__('json').dumps(binding)}",
        "<<<ODD-DATA-abc changed-path-manifest>>>\nsrc/a.ts\nsrc/b.ts\n<<<END-ODD-DATA-abc changed-path-manifest>>>",
        '<<<ODD-DATA-abc findings>>>\n[{"id":"F-1"}]\n<<<END-ODD-DATA-abc findings>>>',
    ]) + "\n"


def ask(sb, prompt, fenced=True):
    import json

    r = run_in(sb, "claude", ["--print"], stdin=prompt)
    assert r.code == 0
    if not fenced:
        assert "```" not in r.stdout, "the provider contract wants one bare JSON object"
        return json.loads(r.stdout)
    m = re.search(r"```json\n(.*)\n```", r.stdout, re.S)
    assert m, r.stdout
    return json.loads(m.group(1))


def test_fake_reviewer_synthesizes_a_schema_shaped_verdict_from_the_prompt_echo_and_the_plan_and_counts_each_run():
    sb = create_sandbox()
    try:
        binding = {"subject_hash": "sha256:" + "a" * 64, "lens": "risk"}
        clean = ask(sb, reviewer_prompt("lens", "risk", binding))
        assert clean["subject_hash"] == binding["subject_hash"], "the binding is echoed verbatim"
        assert clean["findings"] == [] and clean["inspection"] == {"status": "completed", "paths": ["src/a.ts", "src/b.ts"]}
        finding = {"location": "src/a.ts:1", "severity": "CRITICAL"}
        sb.set_verdicts({"findings": {"risk": [finding]}})
        assert ask(sb, reviewer_prompt("lens", "risk", binding))["findings"] == [finding]
        assert ask(sb, reviewer_prompt("lens", "resilience", binding))["findings"] == [], "a lens that is not in the plan reports none"
        refuted = ask(sb, reviewer_prompt("refuter", None, {"refuter_request_hash": "sha256:" + "b" * 64}))
        assert [[x["finding_id"], x["outcome"]] for x in refuted["results"]] == [["F-1", "corroborated"]]
        validator = {"targeted_validation_request_hash": "sha256:" + "c" * 64}
        assert ask(sb, reviewer_prompt("validator", None, validator))["original_criteria"]["passed"] is True
        sb.set_verdicts({"validatorPasses": False})
        assert ask(sb, reviewer_prompt("validator", None, validator))["original_criteria"]["passed"] is False
        assert sb.count_model_runs() == 6
    finally:
        sb.cleanup()


def test_fake_claude_also_answers_the_upstream_provider_prompts_from_the_same_verdict_plan():
    import json

    sb = create_sandbox()
    try:
        subject = "sha256:" + "d" * 64

        def lens(name):
            return "\n".join([
                "GENTLE_AI_REVIEW_BINDING " + json.dumps({"lineage": "l", "target": "t", "lens": name, "order": 0, "subject_hash": subject}),
                "GENTLE_AI_REVIEW_CONTEXT " + json.dumps({"changed_path_manifest": [{"path": "src/a.ts"}, {"path": "src/b.ts"}]}),
                "GENTLE_AI_REVIEW_INSTRUCTION",
            ]) + "\n"

        clean = ask(sb, lens("review-risk"), fenced=False)
        assert clean["subject_hash"] == subject and clean["inspection"] == {"status": "completed", "paths": ["src/a.ts", "src/b.ts"]} and clean["findings"] == []
        finding = {"location": "src/a.ts:1", "severity": "CRITICAL"}
        sb.set_verdicts({"findings": {"risk": [finding]}})
        assert ask(sb, lens("review-risk"), fenced=False)["findings"] == [finding], "the plan is keyed by the short lens name"
        assert ask(sb, lens("review-resilience"), fenced=False)["findings"] == []
        validator = "You are the read-only targeted fix validator.\n\nInput:\n" + json.dumps({"validation_request": {"request_hash": "sha256:" + "e" * 64, "correction_target_identity": "sha256:" + "f" * 64}}) + "\n\nOutput schema:\n{}\n"
        ok = ask(sb, validator, fenced=False)
        assert ok["targeted_validation_request_hash"] == "sha256:" + "e" * 64 and ok["correction_target_identity"] == "sha256:" + "f" * 64
        assert [ok["original_criteria"]["passed"], ok["correction_regression"]["passed"], ok["follow_ups"]] == [True, True, []]
        sb.set_verdicts({"validatorPasses": False})
        assert ask(sb, validator, fenced=False)["original_criteria"]["passed"] is False
        refuter = "Refute.\n\nInput:\n" + json.dumps({"schema": "gentle-ai.review-provider-refuter-request/v1", "request_hash": "sha256:" + "a" * 64, "claims": [{"finding_id": "R1-001"}]}) + "\n\nOutput schema:\n{}\n"
        refuted = ask(sb, refuter, fenced=False)
        assert refuted["refuter_request_hash"] == "sha256:" + "a" * 64 and [[x["finding_id"], x["outcome"]] for x in refuted["results"]] == [["R1-001", "corroborated"]]
        assert sb.count_model_runs() == 6, "lens x3, validator x2, refuter x1"
    finally:
        sb.cleanup()


def test_a_setup_failure_removes_the_half_built_sandbox_before_it_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "no-git-here"))
    tempfile.tempdir = None  # tempfile caches the temp dir: re-read TMPDIR
    try:
        with pytest.raises(FileNotFoundError):
            create_sandbox()
        assert list(tmp_path.iterdir()) == []
    finally:
        tempfile.tempdir = None


# ---- journeys against the runner ----

def example_status_journey():
    """The one trivial journey: sandbox + counting shims + fresh MCP processes + metrics + projection against odd's real review server, with the fake `claude` on PATH."""

    def list_tools(env):
        tools = env.mcp_tools()
        return {"ok": "review_status" in tools, "observed": {"review_tools_listed": "review_status" in tools}}

    def status(env):
        r = env.mcp_call("review_status")
        j = r["json"] or {}
        return {"ok": not r["is_error"], "observed": {"operation": j.get("operation"), "action": j.get("action")}}

    return Journey(id="example-status-clean-repo", description="list tools then review_status on a clean repo", expected={"review_tools_listed": True, "operation": "review.status", "action": "stop"},
                   steps=[Step("list review tools", "agent", list_tools), Step("review_status", "agent", status)])


def test_example_journey_drives_odds_real_mcp_server_end_to_end_with_a_fake_claude():
    row = run_journey(example_status_journey())
    assert row["status"] == "passed", row
    m = row["metrics"]
    assert (m["commands_to_completion"]["value"], m["human_prompts"]["value"], m["model_runs"]["value"], m["model_runs"]["derivation"]) == (2, 0, 0, "measured")
    assert m["human_surface_bytes"]["value"] > 100, "tool text bytes are counted"
    assert m["git_subprocesses"]["value"] >= 1, "the status tool shells out to git through the counted PATH"
    assert m["latency"]["mcp.review_status"]["samples"] == 1 and m["latency"]["mcp.review_status"]["median_ms"] > 0
    assert validate_result(__import__("json").loads(__import__("json").dumps(build_result("odd", [row], "x", "y", "z")))) == []


def test_a_journey_whose_projection_differs_from_expected_is_failed_not_passed():
    j = example_status_journey()
    j.expected = {**j.expected, "action": "proceed"}
    row = run_journey(j)
    assert row["status"] == "failed" and row["metrics"]


def test_the_journey_env_hands_subjects_black_box_commands_that_run():
    cmds = odd_commands()
    for argv in (cmds.server, cmds.hook, cmds.review_mode):
        assert argv[0] == sys.executable and argv[1:3] == ["-m", "odd_claude.cli.main"]
    r = subprocess.run([*cmds.review_mode, "status", "--json", "--data-dir", tempfile.gettempdir()], capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"], "HOME": tempfile.gettempdir()})
    assert r.returncode == 0, r.stderr


def test_steps_feed_human_prompts_blocks_recovery_round_trips_and_the_sandbox_is_removed():
    seen = {}

    def ask_(env):
        seen["root"] = env.sandbox.root
        env.see("question text")
        return {"ok": True}

    j = Journey(id="synthetic", description="synthetic", expected={"done": True}, steps=[
        Step("ask", "human", ask_, human_text="x" * 40),
        Step("blocked", "agent", lambda env: {"ok": False, "block": "in_band"}),
        Step("retry", "agent", lambda env: {"ok": True, "observed": {"done": True}}),
    ])
    row = run_journey(j)
    assert row["status"] == "passed"
    m = row["metrics"]
    assert (m["human_prompts"]["value"], m["manual_tokens"]["value"], m["manual_tokens"]["derivation"]) == (1, 10, "proxy")
    assert (m["commands_to_completion"]["value"], m["blocks"]["value"]["in_band"], m["recovery_round_trips"]["value"], m["human_surface_bytes"]["value"]) == (2, 1, 1, 13)
    assert not os.path.exists(seen["root"])


def test_a_step_that_hangs_fails_the_journey_at_its_deadline():
    j = Journey(id="slow", description="", expected={}, deadline_ms=200, steps=[Step("hang", "agent", lambda env: time.sleep(30) or {"ok": True})])
    row = run_journey(j)
    assert row["status"] == "failed" and "deadline" in row["reason"]


def test_a_step_that_reports_ok_false_without_a_block_class_fails_the_journey():
    j = Journey(id="silent-failure", description="", expected={"done": True}, steps=[Step("quietly broken", "agent", lambda env: {"ok": False, "observed": {"done": True}})])
    row = run_journey(j)
    assert row["status"] == "failed" and re.search(r"quietly broken.*ok:false.*without a block class", row["reason"])
    blocked = Journey(id="blocked-ok", description="", expected={"done": True}, steps=[Step("blocked", "agent", lambda env: {"ok": False, "block": "in_band", "observed": {"done": True}})])
    assert run_journey(blocked)["status"] == "passed", "ok:false with a block class is a block, not a failure"


def test_when_the_deadline_wins_the_in_flight_body_is_cancelled_no_process_starts_after_the_row_is_built(tmp_path):
    late = tmp_path / "late.txt"
    after = {}

    def hang_then_act(env):
        time.sleep(0.7)
        try:
            env.run_cli("late", sys.executable, ["-c", f"open({str(late)!r}, 'w').write('x')"])
            after["v"] = "ran"
        except Exception as e:  # noqa: BLE001
            after["v"] = str(e)
        return {"ok": True}

    row = run_journey(Journey(id="deadline-cancels", description="", expected={}, deadline_ms=250, steps=[Step("hang then act", "agent", hang_then_act)]))
    assert row["status"] == "failed" and "deadline" in row["reason"]
    before = repr(row)
    time.sleep(1.2)
    assert not late.exists(), "the late step spawned a process after the row was built"
    assert re.search(r"aborted", after["v"]), "the late operation was refused"
    assert repr(row) == before


def test_a_sandbox_that_cannot_be_created_yields_a_failed_row_never_a_raise_and_leaks_no_temp_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "no-git-here"))
    tempfile.tempdir = None
    try:
        row = run_journey(example_status_journey())
    finally:
        tempfile.tempdir = None
    assert row["status"] == "failed" and "sandbox setup failed" in row["reason"]
    monkeypatch.setenv("PATH", os.environ["PATH"])
    assert validate_result(build_result("odd", [row], "x", "y", "z")) == []
    assert list(tmp_path.iterdir()) == [], "the half-built sandbox was removed"


# ---- subject-neutral step model ----

def scripted(script, seen=None):
    """A subject that only replays scripted observations: the step model and the accounting are tested without any odd code."""
    seen = seen if seen is not None else {}

    class Scripted:
        name = "odd"

        def open(self, env, fixture):
            seen["fixture"], seen["origin"] = fixture, env.sandbox.origin is not None
            seen["setup_git"] = env.sandbox.git(["log", "--oneline"])  # uncounted setup git
            env.run_hook("setup", sys.executable, ["-c", "0"])  # setup latency must not leak into the journey
            counter = {"n": 0}

            class Session:
                def exec(self, step):
                    counter["n"] += 1
                    return script(step, counter["n"] - 1)

            return Session()

    return Scripted()


def make_def(**over):
    d = dict(id="synthetic-def", description="synthetic", fixture={"change": "none"}, steps=[
        {"do": {"kind": "inspect"}, "expect": {"outcome": "inspected", "lineages": 0}},
        {"do": {"kind": "gateCheck", "command": "push"}, "expect": {"outcome": "deny", "gate": "deny", "reason": "review_due"}},
        {"do": {"kind": "status"}, "expect": {"outcome": "status", "next": "stop"}},
    ])
    d.update(over)
    return JourneyDef(**d)


def one(**over):
    return make_def(steps=[{"do": {"kind": "inspect"}, "expect": {"outcome": "inspected", "lineages": 0}}], **over)


def test_a_journey_definition_is_data_its_projection_is_one_normalized_entry_per_step_in_order():
    assert expected_projection(make_def()) == {"steps": [
        {"step": "inspect", "outcome": "inspected", "lineages": 0},
        {"step": "gateCheck", "outcome": "deny", "gate": "deny", "reason": "review_due"},
        {"step": "status", "outcome": "status", "next": "stop"},
    ]}


def test_event_steps_account_friction_only_from_the_events_the_subject_reports_setup_is_never_counted():
    seen = {}

    def script(step, n):
        if n == 0:
            return Observation({"outcome": "inspected", "lineages": 0}, [{"kind": "command"}, {"kind": "command"}, {"kind": "human_prompt", "text": "x" * 40}, {"kind": "surface", "bytes": 100}, {"kind": "latency", "op": "synthetic.op", "ms": 5}, {"kind": "model_run"}, {"kind": "git_subprocess"}])
        if n == 1:
            return Observation({"outcome": "deny", "gate": "deny", "reason": "review_due"}, [{"kind": "command"}, {"kind": "block", "class": "in_band"}, {"kind": "block", "class": "by_design"}])
        return Observation({"outcome": "status", "next": "stop"}, [{"kind": "command"}])

    d = make_def(ref_id="j05-gate-without-any-review", fixture={"change": "high", "origin": True, "rdd": "on"})
    row = run_journey(to_journey(d, scripted(script, seen)))
    assert row["status"] == "passed", row
    assert row["ref_id"] == "j05-gate-without-any-review"
    assert seen["fixture"] == {"change": "high", "origin": True, "rdd": "on"} and seen["origin"] is True and "bench: initial" in seen["setup_git"]
    m = row["metrics"]
    assert m["commands_to_completion"]["value"] == 4, "only `command` events count, not the steps themselves"
    assert (m["human_prompts"]["value"], m["manual_tokens"]["value"]) == (1, 10)
    assert m["blocks"]["value"] == {"self_recovered": 0, "in_band": 1, "out_of_band": 0, "by_design": 1, "dead_end": 0}
    assert m["recovery_round_trips"]["value"] == 1, "the success right after the blocked step is one recovery"
    assert (m["model_runs"]["value"], m["git_subprocesses"]["value"], m["human_surface_bytes"]["value"]) == (1, 1, 100)
    assert list(m["latency"]) == ["synthetic.op"], "setup latency is dropped"
    assert row["outcome"] == expected_projection(d)


def test_an_explicit_recovery_event_counts_and_an_events_step_is_not_also_a_command():
    subject = scripted(lambda step, n: Observation({"outcome": "status", "next": "stop"}, [{"kind": "recovery"}]))
    row = run_journey(to_journey(make_def(steps=[{"do": {"kind": "status"}, "expect": {"outcome": "status", "next": "stop"}}]), subject))
    assert row["status"] == "passed"
    assert (row["metrics"]["recovery_round_trips"]["value"], row["metrics"]["commands_to_completion"]["value"], row["metrics"]["blocks"]["value"]["in_band"]) == (1, 0, 0)


def test_facts_that_differ_from_the_expectation_fail_the_journey_and_still_report_metrics():
    subject = scripted(lambda step, n: Observation({"outcome": "allow", "gate": "allow"}, [{"kind": "command"}]))
    row = run_journey(to_journey(make_def(steps=[{"do": {"kind": "gateCheck", "command": "push"}, "expect": {"outcome": "deny", "gate": "deny", "reason": "review_due"}}]), subject))
    assert row["status"] == "failed" and "differs from expected" in row["reason"]
    assert row["metrics"]["commands_to_completion"]["value"] == 1


def test_a_subject_that_raises_fails_the_journey_with_its_message_and_the_sandbox_is_removed():
    seen = {}

    class Boom:
        name = "odd"

        def open(self, env, fixture):
            seen["root"] = env.sandbox.root

            class S:
                def exec(self, step):
                    raise RuntimeError("boom")

            return S()

    row = run_journey(to_journey(make_def(), Boom()))
    assert row["status"] == "failed" and "boom" in row["reason"] and not os.path.exists(seen["root"])


def test_a_subject_can_declare_a_journey_unsupported_up_front_nothing_runs():
    opened = []

    class Unsupported:
        name = "oracle"

        def unsupported(self, d):
            return "the product has no such thing"

        def open(self, env, fixture):
            opened.append(1)

    row = run_journey(to_journey(one(ref_id="j05-gate-without-any-review"), Unsupported()))
    assert [row["status"], row["reason"], row["outcome"], row["metrics"], row["ref_id"], opened] == ["unsupported", "the product has no such thing", None, None, "j05-gate-without-any-review", []]
    res = build_result("oracle", [row], "x", "y", "z")
    assert validate_result(res) == [] and res["aggregate"]["counts"] == {"passed": 0, "failed": 0, "unsupported": 1}


def test_an_unsupported_error_mid_journey_marks_the_row_unsupported_not_failed_and_cleans_up():
    seen = {}

    class Mid:
        name = "oracle"

        def open(self, env, fixture):
            seen["root"] = env.sandbox.root

            class S:
                def exec(self, step):
                    raise UnsupportedError("no such route in this version")

            return S()

    row = run_journey(to_journey(one(), Mid()))
    assert [row["status"], row["reason"], row["metrics"], row["outcome"]] == ["unsupported", "no such route in this version", None, None]
    assert not os.path.exists(seen["root"])


def test_a_subject_can_replace_the_expected_projection_where_its_product_legitimately_differs():
    facts = Observation({"outcome": "inspected", "lineages": 0, "mode": "on"}, [])

    class Own:
        name = "oracle"

        def expected(self, d):
            return {"steps": [{"step": "inspect", "outcome": "inspected", "lineages": 0, "mode": "on"}]}

        def open(self, env, fixture):
            class S:
                def exec(self, step):
                    return facts

            return S()

    class Plain(Own):
        name = "odd"

        def expected(self, d):
            return None

    assert run_journey(to_journey(one(), Own()))["status"] == "passed"
    assert run_journey(to_journey(one(), Plain()))["status"] == "failed", "without the override the shared expectation applies"


def test_run_cli_runs_one_process_in_the_sandbox_env_or_the_env_the_subject_gives_and_counts_stdout_and_stderr():
    seen = {}

    class Probe:
        name = "oracle"

        def open(self, env, fixture):
            class S:
                def exec(self, step):
                    a = env.run_cli("probe_a", sys.executable, ["-c", "import os, sys; sys.stdout.write(os.environ['HOME'] + '|' + os.getcwd()); sys.stderr.write('err!')"])
                    seen["home"], seen["cwd"] = a.stdout.split("|")
                    b = env.run_cli("probe_b", sys.executable, ["-c", "import os; print(os.environ.get('ODD_PROBE', 'unset'), end='')"], env={**env.sandbox.env, "ODD_PROBE": "mine"})
                    seen["own"] = b.stdout
                    return Observation({"outcome": "inspected", "lineages": 0}, [])

            return S()

    row = run_journey(to_journey(one(), Probe()))
    assert row["status"] == "passed", row
    assert "odd-bench-" in seen["home"] and "odd-bench-" in seen["cwd"] and seen["own"] == "mine"
    assert sorted(row["metrics"]["latency"]) == ["cli.probe_a", "cli.probe_b"]
    assert row["metrics"]["human_surface_bytes"]["value"] == len(f"{seen['home']}|{seen['cwd']}".encode()) + len(b"err!") + len(b"mine")


def test_a_not_comparable_event_marks_the_row_with_its_reason_once_a_row_without_one_has_no_field():
    reason = "the gate reported delivery=unmanaged"
    subject = scripted(lambda step, n: Observation({"outcome": "inspected", "lineages": 0}, [{"kind": "not_comparable", "reason": reason}, {"kind": "not_comparable", "reason": reason}, {"kind": "command"}]))
    row = run_journey(to_journey(one(), subject))
    assert row["status"] == "passed" and row["not_comparable"] == [reason]
    assert row["metrics"]["commands_to_completion"]["value"] == 1, "the mark is not a command"
    plain = run_journey(to_journey(one(), scripted(lambda step, n: Observation({"outcome": "inspected", "lineages": 0}, []))))
    assert "not_comparable" not in plain
    assert validate_result(build_result("oracle", [row], "x", "y", "z")) == []
