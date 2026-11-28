"""Port of v9 installer/deps.spec.ts. Intended difference: uv and gh are probed too, and a missing one is a manual step (v10 needs both); the optional
npm probe is kept only to offer the v9 codegraph install. Fakes are inlined (the update kit belongs to a later task)."""
import pytest

from odd_claude.installer.deps import ENGRAM_URL, detect_deps, install_deps, plan_deps
from odd_claude.installer.mcp import RunResult

PROBES = ["engram version", "codegraph --version", "brew --version", "npm --version", "uv --version", "gh --version"]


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


def probes(present, missing=()):
    """Tools in `present` answer their version probe (uv and gh too, unless listed in `missing`); everything else is 'not found'."""
    have = set(present) | ({"uv", "gh"} - set(missing))

    def respond(c):
        if key(c) in PROBES:
            return ok("1.0.0\n") if c[0] in have else fail("command not found", 127)
        return None
    return respond


def test_detect_probes_engram_codegraph_brew_npm_uv_and_gh_with_the_exact_argv():
    runner, calls = fake_runner(probes(["engram", "brew"], missing=["uv"]))
    d = detect_deps(runner)
    assert [key(c) for c in calls] == PROBES
    assert d == {"engram": True, "codegraph": False, "brew": True, "npm": False, "uv": False, "gh": True}


def test_detect_treats_a_throwing_runner_as_absent():
    def runner(c, a, env=None):
        raise OSError("spawnSync ENOENT")

    assert detect_deps(runner) == ALL_ABSENT


def test_detect_passes_env_to_every_probe():
    seen = []
    detect_deps(lambda c, a, env=None: seen.append(env) or ok(), {"X": "1"})
    assert seen == [{"X": "1"}] * 6


ALL_ABSENT = {"engram": False, "codegraph": False, "brew": False, "npm": False, "uv": False, "gh": False}
READY = {**ALL_ABSENT, "uv": True, "gh": True}


def cmds(action):
    return [" ".join([s["cmd"], *s["args"]]) for s in action["steps"]]


def test_plan_skips_what_is_installed():
    plan = plan_deps({**READY, "engram": True, "codegraph": True})
    assert [[p["name"], p["status"]] for p in plan] == [["engram", "present"], ["codegraph", "present"]]


def test_plan_the_brew_and_npm_installs_exactly_as_v9():
    plan = plan_deps({**READY, "brew": True, "npm": True})
    assert cmds(plan[0]) == ["brew install gentleman-programming/tap/engram", "engram setup claude-code"]
    assert cmds(plan[1]) == ["npm install -g @colbymchenry/codegraph"]
    assert [p["status"] for p in plan] == ["install", "install"]


def test_plan_gives_manual_instructions_without_brew_or_npm_with_the_v9_texts():
    plan = plan_deps(READY)
    assert [p["status"] for p in plan] == ["manual", "manual"]
    assert ENGRAM_URL == "https://github.com/Gentleman-Programming/engram"
    assert plan[0]["instructions"] == f"Homebrew was not found. Install Engram manually ({ENGRAM_URL}), then run `engram setup claude-code`."
    assert plan[1]["instructions"] == "npm was not found. Install codegraph manually with `npm install -g @colbymchenry/codegraph`."


def test_plan_lists_a_missing_uv_or_gh_as_a_manual_step_after_the_v9_entries():
    plan = plan_deps({**ALL_ABSENT, "engram": True, "codegraph": True, "uv": True})
    assert [[p["name"], p["status"]] for p in plan] == [["engram", "present"], ["codegraph", "present"], ["gh", "manual"]]
    assert plan[2]["steps"] == [] and "required" in plan[2]["instructions"] and "gh" in plan[2]["instructions"]
    both = plan_deps({**ALL_ABSENT, "engram": True, "codegraph": True})
    assert [p["name"] for p in both[2:]] == ["uv", "gh"] and all(p["status"] == "manual" for p in both[2:])


def test_install_reports_a_missing_uv_as_manual_without_asking():
    runner, calls = fake_runner(probes(["engram", "codegraph"], missing=["uv"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a["name"]) or True)
    assert asked == []
    assert [[r["name"], r["status"]] for r in res] == [["engram", "skipped"], ["codegraph", "skipped"], ["uv", "manual"]]
    assert "uv" in res[2]["detail"]
    assert len(calls) == 6


def test_install_runs_the_exact_commands_in_order_after_confirmation():
    runner, calls = fake_runner(probes(["brew", "npm"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a["name"]) or True)
    assert asked == ["engram", "codegraph"]
    assert [key(c) for c in calls[6:]] == ["brew install gentleman-programming/tap/engram", "engram setup claude-code", "npm install -g @colbymchenry/codegraph"]
    assert [[r["name"], r["status"]] for r in res] == [["engram", "installed"], ["codegraph", "installed"]]
    assert res[0]["detail"] == "brew install gentleman-programming/tap/engram; engram setup claude-code"


def test_never_calls_codegraph_install():
    runner, calls = fake_runner(probes(["brew", "npm"]))
    install_deps(runner, lambda a: True)
    assert not any(c[0] == "codegraph" and c[1][0] == "install" for c in calls)


def test_skips_installed_deps_without_asking():
    runner, calls = fake_runner(probes(["engram", "codegraph", "brew", "npm"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a) or True)
    assert asked == [] and len(calls) == 6
    assert [r["status"] for r in res] == ["skipped", "skipped"]
    assert res[0]["detail"] == "already installed"


def test_installs_nothing_when_confirm_declines():
    runner, calls = fake_runner(probes(["brew", "npm"]))
    res = install_deps(runner, lambda a: False)
    assert len(calls) == 6, "only the probes ran"
    assert [r["status"] for r in res] == ["declined", "declined"]
    assert res[0]["detail"] == "not confirmed, nothing installed"


def test_only_a_true_confirm_installs_and_a_throwing_confirm_declines():
    runner, calls = fake_runner(probes(["brew", "npm"]))
    assert install_deps(runner, lambda a: "yes")[0]["status"] == "declined"

    def boom(a):
        raise RuntimeError("x")

    assert install_deps(runner, boom)[0]["status"] == "declined"
    assert not any(c[1][0] == "install" for c in calls)


def test_reports_manual_instructions_for_engram_without_brew_and_does_not_ask():
    runner, calls = fake_runner(probes(["npm"]))
    asked = []
    res = install_deps(runner, lambda a: asked.append(a["name"]) or True)
    assert asked == ["codegraph"]
    assert res[0]["status"] == "manual" and ENGRAM_URL in res[0]["detail"]
    assert not any(c[0] == "brew" and c[1][0] == "install" for c in calls)


def test_reports_a_failure_per_dependency_and_keeps_going():
    runner, _ = fake_runner(lambda c: fail("brew exploded") if key(c).startswith("brew install") else probes(["brew", "npm"])(c))
    res = install_deps(runner, lambda a: True)
    assert res[0]["status"] == "failed"
    assert res[0]["detail"] == "brew install gentleman-programming/tap/engram: brew exploded"
    assert res[1]["status"] == "installed"


def test_does_not_throw_when_the_runner_throws_and_skips_engram_setup_after_a_failed_install():
    calls = []

    def runner(cmd, args, env=None):
        calls.append(f"{cmd} {' '.join(args)}")
        if args[0] == "install":
            raise OSError("spawn failed")
        return probes(["brew", "npm"])((cmd, args)) or ok()

    res = install_deps(runner, lambda a: True)
    assert [r["status"] for r in res] == ["failed", "failed"] and "spawn failed" in res[0]["detail"]
    assert "engram setup claude-code" not in calls


def test_reports_a_failing_engram_setup_as_a_failure():
    runner, _ = fake_runner(lambda c: fail("setup failed") if key(c) == "engram setup claude-code" else probes(["brew", "npm"])(c))
    res = install_deps(runner, lambda a: a["name"] == "engram")
    assert res[0]["status"] == "failed" and "setup failed" in res[0]["detail"]
    assert res[1]["status"] == "declined"


def test_failure_text_uses_exit_code_when_stderr_and_stdout_are_empty():
    runner, _ = fake_runner(lambda c: RunResult(3, "", "") if key(c).startswith("brew install") else probes(["brew", "npm"])(c))
    assert install_deps(runner, lambda a: True)[0]["detail"].endswith(": exit 3")
