"""One eval run = fresh workspace + isolated Claude Code state + `claude -p` + hidden-test grading; `run_eval` loops with a global budget guard."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..process import run_process
from .argv import ODD_OUTPUT_STYLE, build_claude_argv
from .install import InstallContext, install_odd
from .isolation import ARM_MODE, LEGACY_PLUGIN_ID, build_run_env, is_installed_arm, prepare_isolation, run_dirs
from .stream import parse_stream
from .tasks import EvalTask

# Error for the skills arm without `--skills-installer` (odd-skills lives in its own repository).
SKILLS_INSTALLER_REQUIRED = "--skills-installer is required for the skills arm (odd-skills now lives in its own repository, e.g. ../odd-skills/install.sh)"
SKILLS_AGENT = "odd-worker"
RUN_SCHEMA = "odd-claude.eval-run/v1"


@dataclass
class EvalOptions:
    tasks: list[EvalTask]
    arms: list[str]
    trials: int
    source_dir: str  # the repository checkout the installer installs from (`--source`)
    claude_bin: str
    model: str
    max_budget_usd: float
    max_turns: int
    total_budget_usd: float
    out_dir: str
    install_odd: Callable[[InstallContext], None] | None = None  # defaults to the real installer; tests inject a recorder
    skills_installer: str | None = None  # install.sh of odd-skills run for arm `skills` (required: odd-skills lives in its own repository)
    base_env: Mapping[str, str | None] | None = None  # parent environment the run env is derived from (defaults to os.environ)
    keep_workspaces: bool = False
    on_record: Callable[[dict[str, Any]], None] | None = None


@dataclass
class PlannedRun:
    task: EvalTask
    arm: str
    trial: int


def plan_runs(tasks: list[EvalTask], arms: list[str], trials: int) -> list[PlannedRun]:
    """Trial-major order (trial, task, arm) so a budget stop leaves balanced coverage."""
    return [PlannedRun(task, arm, trial) for trial in range(1, trials + 1) for task in tasks for arm in arms]


_TEST_FILE = re.compile(r"(^|/)(tests?|__tests__)/|\.(test|spec)\.[cm]?[jt]sx?$")


def _list_files(root: str) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules")]
        out += [os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/") for f in filenames]
    return sorted(out)


def hash_tests(root: str) -> dict[str, str]:
    """path -> sha256 of every visible test file under `root`."""
    m: dict[str, str] = {}
    for f in _list_files(root):
        if _TEST_FILE.search(f):
            with open(os.path.join(root, f), "rb") as fh:
                m[f] = hashlib.sha256(fh.read()).hexdigest()
    return m


def tests_modified(before: dict[str, str], after: dict[str, str]) -> bool:
    """A shipped test file that is now missing or has different content. New test files do not count."""
    return any(after.get(f) != h for f, h in before.items())


def _git(args: list[str], cwd: str, env: Mapping[str, str]) -> None:
    subprocess.run(["git", *args], cwd=cwd, env=dict(env), capture_output=True, check=True)


def proof_mismatches(arm: str, r: Mapping[str, Any]) -> list[str]:
    """Differences between what the arm promises and what the init/hook messages showed."""
    legacy = LEGACY_PLUGIN_ID in (r.get("observed_plugins") or [])
    out: list[str] = []
    worker = SKILLS_AGENT in (r.get("observed_agents") or [])
    if legacy:
        out.append(f"arm {arm} loaded the legacy plugin {LEGACY_PLUGIN_ID}")
    if arm == "none":
        if worker:
            out.append(f"arm none lists the {SKILLS_AGENT} agent")
        return out
    if arm == "skills":
        if not worker:
            out.append(f"init agents {json.dumps(r.get('observed_agents'))} lack {SKILLS_AGENT}")
        return out
    if not worker:
        out.append(f"init agents {json.dumps(r.get('observed_agents'))} lack {SKILLS_AGENT} (odd-claude not installed)")
    if r.get("observed_output_style") != ODD_OUTPUT_STYLE:
        out.append(f'output style {json.dumps(r.get("observed_output_style"))}, expected "{ODD_OUTPUT_STYLE}"')
    if r.get("observed_delegation") != ARM_MODE[arm]:
        out.append(f'delegation mode {json.dumps(r.get("observed_delegation"))}, expected "{ARM_MODE[arm]}"')
    return out


def _now_iso() -> str:
    n = datetime.now(UTC)
    return n.strftime("%Y-%m-%dT%H:%M:%S.") + f"{n.microsecond // 1000:03d}Z"


def run_one(run: PlannedRun, o: EvalOptions) -> dict[str, Any]:
    task, arm, trial = run.task, run.arm, run.trial
    root = tempfile.mkdtemp(prefix="odd-eval-run-")
    rec: dict[str, Any] = {
        "schema": RUN_SCHEMA, "run_id": f"{task.id}.{arm}.{trial}", "task": task.id, "kind": task.kind, "size": task.size, "arm": arm, "trial": trial, "model": o.model,
        "started_at": _now_iso(), "status": "ok", "error": None, "exit_code": None, "timed_out": False, "wall_ms": 0,
        "cost_usd": None, "tokens": None, "tokens_by_model": None, "num_turns": None, "duration_ms": None, "subagents": 0,
        "is_error": None, "result_subtype": None, "result_found": False, "observed_delegation": None, "observed_plugins": None, "observed_output_style": None, "observed_agents": None, "observed_skills": None,
        "skills_installed": False, "odd_installed": False, "sandboxed": True, "permission_denials": None, "passed": None, "grade_exit_code": None, "visible_tests_modified": None,
        **({"difficulty": task.difficulty} if task.difficulty is not None else {}),
    }
    try:
        dirs, ws = run_dirs(root), os.path.join(root, "workspace")
        prepare_isolation(dirs, arm)
        env = build_run_env(o.base_env if o.base_env is not None else os.environ, dirs, arm)
        if arm == "skills":
            if o.skills_installer is None:
                raise RuntimeError(SKILLS_INSTALLER_REQUIRED)
            installer = os.path.abspath(o.skills_installer)
            rec["skills_installer"] = os.path.relpath(installer, os.getcwd())
            inst = run_process("sh", [installer, "--target", dirs.config], cwd=root, env=env, deadline_ms=60_000)
            if inst.code != 0 or inst.timed_out:
                raise RuntimeError(f"odd-skills install failed (exit {inst.code}{', timed out' if inst.timed_out else ''}): {inst.stderr.strip()[:500]}")
            rec["skills_installed"] = True
        if is_installed_arm(arm):
            (o.install_odd or install_odd)(InstallContext(o.source_dir, dirs, env, o.claude_bin))
            rec["odd_installed"] = True
        shutil.copytree(os.path.join(task.dir, "repo"), ws)
        _git(["init", "-q", "-b", "main"], ws, env)
        _git(["add", "-A"], ws, env)
        _git(["commit", "-q", "-m", "eval: initial"], ws, env)
        before = hash_tests(ws)

        argv = build_claude_argv(task.prompt, arm, o.model, o.max_turns, o.max_budget_usd, task.allowed_tools)
        t0 = time.perf_counter()
        res = run_process(o.claude_bin, argv, cwd=ws, env=env, deadline_ms=task.timeout_s * 1000)
        rec["wall_ms"] = round((time.perf_counter() - t0) * 1000)
        rec["exit_code"], rec["timed_out"] = res.code, res.timed_out
        os.makedirs(os.path.join(o.out_dir, "streams"), exist_ok=True)
        with open(os.path.join(o.out_dir, "streams", f"{rec['run_id']}.jsonl"), "w", encoding="utf-8") as f:
            f.write(res.stdout)
        p = parse_stream(res.stdout)
        for k in ("cost_usd", "tokens", "tokens_by_model", "num_turns", "duration_ms", "subagents", "is_error", "result_subtype", "result_found", "observed_delegation", "observed_plugins", "observed_output_style", "observed_agents", "observed_skills", "permission_denials"):
            rec[k] = p[k]
        rec["status"] = "timeout" if res.timed_out else "ok"
        if not res.timed_out and (res.code != 0 or not p["result_found"]):
            rec["status"] = "error"
            rec["error"] = f"claude exited {res.code}{'' if p['result_found'] else ' without a result message'}: {res.stderr.strip()[:300]}"
        # Proof check: a run whose arm was not what it claims must not enter the stats (it is still graded and its cost recorded).
        if rec["status"] == "ok":
            bad = proof_mismatches(arm, rec)
            if bad:
                rec["status"] = "invalid"
                rec["error"] = f"proof mismatch: {'; '.join(bad)}"

        rec["visible_tests_modified"] = tests_modified(before, hash_tests(ws))
        # Grading runs after the session whatever its status: the end state is what counts.
        shutil.copytree(os.path.join(task.dir, "hidden"), os.path.join(ws, "hidden"), dirs_exist_ok=True)
        grade_ms = min(task.timeout_s, 300) * 1000
        g = run_process("sh", ["-c", task.grade], cwd=ws, env=env, deadline_ms=grade_ms)
        rec["grade_exit_code"] = g.code
        rec["passed"] = g.code == 0 and not g.timed_out
        if task.checks:
            results: dict[str, bool] = {}
            for name, cmd in task.checks.items():
                c = run_process("sh", ["-c", cmd], cwd=ws, env=env, deadline_ms=grade_ms)
                results[name] = c.code == 0 and not c.timed_out
            rec["checks"] = results
            rec["passed"] = rec["passed"] and all(results.values())
    except Exception as e:  # noqa: BLE001
        rec["status"], rec["error"] = "error", str(e)
    finally:
        if not o.keep_workspaces:
            shutil.rmtree(root, ignore_errors=True)
    return rec


def run_eval(o: EvalOptions) -> dict[str, Any]:
    os.makedirs(o.out_dir, exist_ok=True)
    file = os.path.join(o.out_dir, "runs.jsonl")
    plan = plan_runs(o.tasks, o.arms, o.trials)
    records: list[dict[str, Any]] = []
    spent = 0.0
    stopped: dict[str, Any] | None = None
    for i, run in enumerate(plan):
        # Guard before starting: the run may cost up to its own cap.
        if spent + o.max_budget_usd > o.total_budget_usd:
            stopped = {"reason": f"accumulated {spent:.2f} USD + per-run cap {o.max_budget_usd:g} USD would exceed the total budget {o.total_budget_usd:g} USD", "skipped": len(plan) - i}
            break
        r = run_one(run, o)
        # A run whose cost is unknown is charged its full cap, the conservative reading.
        spent += r["cost_usd"] if r["cost_usd"] is not None else o.max_budget_usd
        records.append(r)
        with open(file, "a", encoding="utf-8") as f:
            f.write(json.dumps(r) + "\n")
        if o.on_record:
            o.on_record(r)
    return {"records": records, "planned": len(plan), "stopped": stopped, "spent_usd": spent}
