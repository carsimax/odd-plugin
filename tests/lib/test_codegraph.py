"""Port of v9 lib/codegraph.spec.ts (7 cases) plus the helpers the spec does not reach."""
import os
import sys

import pytest

from odd_claude.lib.codegraph import (
    ExecOutcome, WarmupDeps, WarmupPlan, WarmupResult, is_broad_directory, plan_warmup, real_has_index, real_warmup_exec, run_warmup, truthy,
)


def deps(**over) -> WarmupDeps:
    calls: list[list[str]] = []
    logs: list[str] = []

    def ex(cmd, args, o):
        calls.append([cmd, *args])
        return ExecOutcome("ok")

    d = WarmupDeps(env={}, has_index=lambda c: True, is_trusted=lambda c: True, is_broad_dir=lambda c: False, exec=ex, log=logs.append, timeout_ms=1000)
    for k, v in over.items():
        setattr(d, k, v)
    d.calls, d.logs = calls, logs  # type: ignore[attr-defined]
    return d


def test_plan_sync_when_initialized_skip_when_not():
    assert plan_warmup("/p", deps()) == WarmupPlan("sync", "indexed")
    assert plan_warmup("/p", deps(has_index=lambda c: False)) == WarmupPlan("skip", "not-initialized")


def test_plan_init_only_with_opt_in_and_unindexed():
    d = deps(has_index=lambda c: False, env={"ODD_CLAUDE_CODEGRAPH_INIT": "1"})
    assert plan_warmup("/p", d) == WarmupPlan("init", "opt-in")
    d.has_index = lambda c: True
    assert plan_warmup("/p", d).action == "sync"


def test_plan_opt_out_and_broad_always_skip():
    assert plan_warmup("/p", deps(env={"ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"})) == WarmupPlan("skip", "opt-out")
    d = deps(has_index=lambda c: False, is_broad_dir=lambda c: True, env={"ODD_CLAUDE_CODEGRAPH_INIT": "1"})
    assert plan_warmup("/p", d) == WarmupPlan("skip", "home-or-broad-directory")


def test_run_skip_never_executes():
    d = deps(has_index=lambda c: False)
    assert run_warmup("/p", d) == WarmupResult("skip", "not-initialized", "skipped")
    assert d.calls == []


def test_run_sync_and_init_execute_bounded_and_log():
    a = deps()
    assert run_warmup("/p", a).outcome == "ok"
    assert a.calls == [["codegraph", "sync", "/p"]]
    assert "codegraph warm-up sync ok" in "\n".join(a.logs)
    b = deps(has_index=lambda c: False, env={"ODD_CLAUDE_CODEGRAPH_INIT": "1"})
    run_warmup("/p", b)
    assert b.calls == [["codegraph", "init", "-y", "/p"]]
    seen = []
    c = deps(has_index=lambda c: False, env={"ODD_CLAUDE_CODEGRAPH_INIT": "1"}, init_timeout_ms=7, exec=lambda cmd, args, o: seen.append(o) or ExecOutcome("ok"))
    run_warmup("/p", c)
    run_warmup("/p", deps(exec=lambda cmd, args, o: seen.append(o) or ExecOutcome("ok")))
    assert seen == [{"cwd": "/p", "timeout_ms": 7}, {"cwd": "/p", "timeout_ms": 1000}]


@pytest.mark.parametrize("res,expected", [
    (ExecOutcome("missing"), "missing-binary"), (ExecOutcome("timeout"), "timeout"), (ExecOutcome("failed", "exit 2"), "failed"), ("throw", "failed"),
])
def test_run_reports_outcomes_and_never_raises(res, expected):
    def ex(cmd, args, o):
        if res == "throw":
            raise RuntimeError("kaboom")
        return res

    d = deps(exec=ex)
    assert run_warmup("/p", d).outcome == expected
    assert expected in "\n".join(d.logs)
    if res == "throw":
        assert "(kaboom)" in d.logs[0]
    if isinstance(res, ExecOutcome) and res.detail:
        assert "(exit 2)" in d.logs[0]


def test_plan_index_alone_never_warms_up_trust_required():
    assert plan_warmup("/p", deps(is_trusted=lambda c: False)) == WarmupPlan("skip", "untrusted")
    d = deps(is_trusted=lambda c: False, has_index=lambda c: False, env={"ODD_CLAUDE_CODEGRAPH_INIT": "1"})
    assert plan_warmup("/p", d) == WarmupPlan("skip", "untrusted")
    assert run_warmup("/p", deps(is_trusted=lambda c: False)).outcome == "skipped"


def test_a_throwing_log_never_breaks_the_warmup():
    def boom(m):
        raise RuntimeError("log")

    assert run_warmup("/p", deps(log=boom)).outcome == "ok"


def test_truthy_values():
    assert [truthy(v) for v in ("1", "true", "yes", "on")] == [True] * 4
    assert [truthy(v) for v in (None, "", "0", "TRUE", "no", " 1")] == [False] * 6


def test_broad_directory_home_and_root(tmp_path):
    assert is_broad_directory(str(tmp_path), str(tmp_path)) and is_broad_directory(str(tmp_path) + "/", str(tmp_path))
    assert is_broad_directory("/", "/x") and not is_broad_directory(str(tmp_path / "sub"), str(tmp_path))


def test_real_has_index(tmp_path):
    assert not real_has_index(str(tmp_path))
    (tmp_path / ".codegraph").mkdir()
    assert real_has_index(str(tmp_path))


def test_real_warmup_exec_outcomes(tmp_path):
    cwd = str(tmp_path)
    py = sys.executable
    assert real_warmup_exec(py, ["-c", "pass"], {"cwd": cwd, "timeout_ms": 20000}) == ExecOutcome("ok")
    assert real_warmup_exec(py, ["-c", "raise SystemExit(3)"], {"cwd": cwd, "timeout_ms": 20000}) == ExecOutcome("failed", "exit 3")
    assert real_warmup_exec("odd-no-such-binary-xyz", [], {"cwd": cwd, "timeout_ms": 1000}) == ExecOutcome("missing")
    assert real_warmup_exec(py, ["-c", "import time; time.sleep(30)"], {"cwd": cwd, "timeout_ms": 300}) == ExecOutcome("timeout")
    assert real_warmup_exec(py, ["-c", "import os,signal; os.kill(os.getpid(), signal.SIGKILL)"], {"cwd": cwd, "timeout_ms": 20000}) == ExecOutcome("timeout")
    assert real_warmup_exec(py, ["-c", "import os,signal; os.kill(os.getpid(), signal.SIGTERM)"], {"cwd": cwd, "timeout_ms": 20000}) == ExecOutcome("failed", "exit null")
    assert os.path.isdir(cwd)
