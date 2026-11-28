"""Port of v9 installer/deps.spec.ts. Intended differences: the node/npm probe becomes uv and gh; codegraph (a node tool) is no longer installed
through npm, so a missing codegraph is a manual step. Fakes are inlined (the update kit belongs to a later task)."""
import pytest

from odd_claude.installer.deps import ENGRAM_URL, detect_deps, install_deps, plan_deps
from odd_claude.installer.mcp import RunResult

PROBES = ["engram version", "codegraph --version", "brew --version", "uv --version", "gh --version"]


def ok(stdout=""):
    return RunResult(0, stdout, "")


def fail(stderr="boom", code=1):
    return RunResult(code, "", stderr)


def key(call):
    return f"{call[0]} {' '.join(call[1])}"


def fake_runner(respond=None):
    calls = []

    def runner(cmd, args, env=None):
        calls.append((cmd, args))
        r = respond((cmd, args)) if respond else None
        return r if r is not None else ok()

    return runner, calls


def probes(present):
    """Tools in `present` answer their version probe; everything else is 'not found'."""
    def respond(c):
        if key(c) in PROBES:
            return ok("1.0.0\n") if c[0] in present else fail("command not found", 127)
        return None
    return respond


def test_detect_probes_engram_codegraph_brew_uv_and_gh_with_the_exact_argv():
    runner, calls = fake_runner(probes(["engram", "brew", "gh"]))
    d = detect_deps(runner)
    assert [key(c) for c in calls] == PROBES
    assert d == {"engram": True, "codegraph": False, "brew": True, "uv": False, "gh": True}


def test_detect_treats_a_throwing_runner_as_absent():
    def runner(c, a, env=None):
        raise OSError("spawnSync ENOENT")

    assert detect_deps(runner) == {"engram": False, "codegraph": False, "brew": False, "uv": False, "gh": False}


def test_detect_passes_env_to_every_probe():
    seen = []
    detect_deps(lambda c, a, env=None: seen.append(env) or ok(), {"X": "1"})
    assert seen == [{"X": "1"}] * 5


ALL_ABSENT = {"engram": False, "codegraph": False, "brew": False, "uv": False, "gh": False}


def test_plan_skips_what_is_installed():
    plan = plan_deps({**ALL_ABSENT, "engram": True, "codegraph": True})
    assert [[p["name"], p["status"]] for p in plan] == [["engram", "present"], ["codegraph", "present"]]


def test_plan_engram_installs_with_brew():
    plan = plan_deps({**ALL_ABSENT, "brew": True})
    assert [" ".join([s["cmd"], *s["args"]]) for s in plan[0]["steps"]] == ["brew install gentleman-programming/tap/engram", "engram setup claude-code"]
    assert plan[0]["status"] == "install"


def test_plan_codegraph_is_manual_and_never_needs_npm_or_node_to_run_the_installer():
    plan = plan_deps({**ALL_ABSENT, "brew": True, "uv": True, "gh": True})
    assert plan[1]["status"] == "manual" and plan[1]["steps"] == []
    assert "npm install -g @colbymchenry/codegraph" in plan[1]["instructions"]


def test_plan_gives_manual_instructions_without_brew():
    plan = plan_deps(ALL_ABSENT)
    assert [p["status"] for p in plan] == ["manual", "manual"]
    assert ENGRAM_URL == "https://github.com/Gentleman-Programming/engram"
    assert ENGRAM_URL in plan[0]["instructions"]
    assert plan[0]["instructions"] == f"Homebrew was not found. Install Engram manually ({ENGRAM_URL}), then run `engram setup claude-code`."


def test_install_runs_the_engram_steps_in_order_after_confirmation_and_reports_codegraph_manual():
    runner, calls = fake_runner(probes(["brew"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a["name"]) or True)
    assert asked == ["engram"]
    assert [key(c) for c in calls[5:]] == ["brew install gentleman-programming/tap/engram", "engram setup claude-code"]
    assert [[r["name"], r["status"]] for r in res] == [["engram", "installed"], ["codegraph", "manual"]]
    assert res[0]["detail"] == "brew install gentleman-programming/tap/engram; engram setup claude-code"


def test_never_calls_codegraph_install_or_npm():
    runner, calls = fake_runner(probes(["brew"]))
    install_deps(runner, lambda a: True)
    assert not any(c[0] == "codegraph" and c[1][0] == "install" for c in calls)
    assert not any(c[0] == "npm" for c in calls)


def test_skips_installed_deps_without_asking():
    runner, calls = fake_runner(probes(["engram", "codegraph", "brew", "uv", "gh"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a) or True)
    assert asked == [] and len(calls) == 5
    assert [r["status"] for r in res] == ["skipped", "skipped"]
    assert res[0]["detail"] == "already installed"


def test_installs_nothing_when_confirm_declines():
    runner, calls = fake_runner(probes(["brew"]))
    res = install_deps(runner, lambda a: False)
    assert len(calls) == 5, "only the probes ran"
    assert [r["status"] for r in res] == ["declined", "manual"]
    assert res[0]["detail"] == "not confirmed, nothing installed"


def test_only_a_true_confirm_installs_and_a_throwing_confirm_declines():
    runner, calls = fake_runner(probes(["brew"]))
    assert install_deps(runner, lambda a: "yes")[0]["status"] == "declined"

    def boom(a):
        raise RuntimeError("x")

    assert install_deps(runner, boom)[0]["status"] == "declined"
    assert not any(c[0] == "brew" and c[1][0] == "install" for c in calls)


def test_reports_manual_instructions_for_engram_without_brew_and_does_not_ask():
    runner, calls = fake_runner(probes([]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a["name"]) or True)
    assert asked == []
    assert res[0]["status"] == "manual" and ENGRAM_URL in res[0]["detail"]
    assert not any(c[0] == "brew" and c[1][0] == "install" for c in calls)


def test_reports_a_failure_for_a_step_and_keeps_going():
    runner, _ = fake_runner(lambda c: fail("brew exploded") if key(c).startswith("brew install") else probes(["brew"])(c))
    res = install_deps(runner, lambda a: True)
    assert res[0]["status"] == "failed"
    assert res[0]["detail"] == "brew install gentleman-programming/tap/engram: brew exploded"
    assert res[1]["status"] == "manual"


def test_does_not_throw_when_the_runner_throws_and_skips_engram_setup_after_a_failed_install():
    calls = []

    def runner(cmd, args, env=None):
        calls.append(f"{cmd} {' '.join(args)}")
        if args[0] == "install":
            raise OSError("spawn failed")
        return probes(["brew"])((cmd, args)) or ok()

    res = install_deps(runner, lambda a: True)
    assert res[0]["status"] == "failed" and "spawn failed" in res[0]["detail"]
    assert "engram setup claude-code" not in calls


def test_reports_a_failing_engram_setup_as_a_failure():
    runner, _ = fake_runner(lambda c: fail("setup failed") if key(c) == "engram setup claude-code" else probes(["brew"])(c))
    res = install_deps(runner, lambda a: True)
    assert res[0]["status"] == "failed" and "setup failed" in res[0]["detail"]


def test_failure_text_uses_stdout_then_exit_code_when_stderr_is_empty():
    runner, _ = fake_runner(lambda c: RunResult(3, "", "") if key(c).startswith("brew install") else probes(["brew"])(c))
    assert install_deps(runner, lambda a: True)[0]["detail"].endswith(": exit 3")
