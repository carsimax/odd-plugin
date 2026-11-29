"""Dev-only CLI: `python -m bench eval [--tasks a,b] [--arms none,coord-on,coord-off,skills] [--model opus] [--trials 3] [--max-budget-usd 2] [--max-turns 60]
[--total-budget-usd 70] [--skills-installer <path> (required with the skills arm)] [--out <dir>] [--dry-run] [--tasks-dir <dir>] [--claude-bin <path>] [--skip-auth-check] [--keep-workspaces]`"""
import math
import os
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .install import installer_source_error
from .isolation import ARMS, DEFAULT_ARMS, has_auth_env, is_installed_arm
from .report import render_report
from .runner import SKILLS_INSTALLER_REQUIRED, EvalOptions, plan_runs, run_eval
from .tasks import load_tasks

USAGE = "usage: python -m bench eval [--tasks a,b] [--arms none,coord-on,coord-off,skills] [--model opus] [--trials 3] [--max-budget-usd 2] [--max-turns 60] [--total-budget-usd 70] [--skills-installer <path>] [--out <dir>] [--tasks-dir <dir>] [--claude-bin <path>] [--skip-auth-check] [--keep-workspaces] [--dry-run]"


def _repo_root() -> str:
    from ..cli import repo_root

    return str(repo_root())


@dataclass
class CliArgs:
    arms: list[str] = field(default_factory=lambda: list(DEFAULT_ARMS))
    trials: int = 3
    max_budget_usd: float = 2
    max_turns: int = 60
    total_budget_usd: float = 70
    dry_run: bool = False
    tasks_dir: str = ""
    claude_bin: str = "claude"
    model: str = "opus"
    skip_auth_check: bool = False
    keep_workspaces: bool = False
    tasks: list[str] | None = None
    out: str | None = None
    skills_installer: str | None = None


def parse_args(argv: list[str]) -> CliArgs:
    a = CliArgs(tasks_dir=os.path.join(_repo_root(), "bench", "eval-tasks"))
    i = 0

    def pos_num(flag: str, v: str | None) -> float:
        try:
            n = float(v) if v not in (None, "") else math.nan
        except ValueError:
            n = math.nan
        if not math.isfinite(n) or n <= 0:
            raise ValueError(f"{flag} needs a positive number")
        return n

    while i < len(argv):
        flag = argv[i]

        def val() -> str:
            nonlocal i
            i += 1
            if i >= len(argv):
                raise ValueError(f"{flag} needs a value")
            return argv[i]

        if flag == "--tasks":
            a.tasks = [x for x in val().split(",") if x]
        elif flag == "--arms":
            arms = [x for x in val().split(",") if x]
            for x in arms:
                if x not in ARMS:
                    raise ValueError(f'unknown arm "{x}"; available: {", ".join(ARMS)}')
            a.arms = arms
        elif flag == "--trials":
            a.trials = math.floor(pos_num(flag, val()))
        elif flag == "--max-budget-usd":
            a.max_budget_usd = pos_num(flag, val())
        elif flag == "--max-turns":
            a.max_turns = math.floor(pos_num(flag, val()))
        elif flag == "--total-budget-usd":
            a.total_budget_usd = pos_num(flag, val())
        elif flag == "--out":
            a.out = os.path.abspath(val())
        elif flag == "--tasks-dir":
            a.tasks_dir = os.path.abspath(val())
        elif flag == "--claude-bin":
            a.claude_bin = val()
        elif flag == "--model":
            a.model = val()
        elif flag == "--skills-installer":
            p = os.path.abspath(val())
            if not os.path.exists(p):
                raise ValueError(f"--skills-installer: {p} does not exist")
            if not os.path.isfile(p):
                raise ValueError(f"--skills-installer: {p} is not a file")
            a.skills_installer = p
        elif flag == "--dry-run":
            a.dry_run = True
        elif flag == "--skip-auth-check":
            a.skip_auth_check = True
        elif flag == "--keep-workspaces":
            a.keep_workspaces = True
        else:
            raise ValueError(f'unknown option "{flag}"')
        i += 1
    if not a.arms:
        raise ValueError("--arms needs at least one arm")
    if "skills" in a.arms and a.skills_installer is None:
        raise ValueError(SKILLS_INSTALLER_REQUIRED)
    return a


def _g(n: float) -> str:
    return f"{n:g}"


def main(argv: list[str], write: Callable[[str], Any] = sys.stdout.write, env: Mapping[str, str | None] | None = None, install: Any = None) -> int:
    env = os.environ if env is None else env
    a = parse_args(argv)
    tasks = load_tasks(a.tasks_dir, a.tasks)
    plan = plan_runs(tasks, a.arms, a.trials)
    worst = len(plan) * a.max_budget_usd
    if a.dry_run:
        write(f"Plan: {len(tasks)} tasks x {len(a.arms)} arms x {a.trials} trials = {len(plan)} runs\n")
        if "skills" in a.arms:
            write(f"Skills installer: {a.skills_installer}\n")
        for i, r in enumerate(plan):
            write(f"{i + 1:>3}. {r.task.id} arm={r.arm} trial={r.trial}\n")
        write(f"Per-run cap {_g(a.max_budget_usd)} USD (worst case {_g(worst)} USD), total budget guard {_g(a.total_budget_usd)} USD{' (will stop early)' if worst > a.total_budget_usd else ''}. Dry run: nothing executed.\n")
        return 0
    source_dir = _repo_root()
    source_error = installer_source_error(source_dir) if any(is_installed_arm(x) for x in a.arms) else None
    if source_error:
        raise ValueError(source_error)
    if not a.skip_auth_check and not has_auth_env(env):
        raise ValueError("no credential in the environment: runs use a private CLAUDE_CONFIG_DIR, so your stored login is not available. Set ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN (see `claude setup-token`), or pass --skip-auth-check.")
    out_dir = a.out or tempfile.mkdtemp(prefix="odd-eval-out-")
    write(f"Output: {out_dir}\n")

    def on_record(r: dict[str, Any]) -> None:
        passed = "None" if r["passed"] is None else str(r["passed"]).lower()
        write(f"{r['run_id']}: {r['status']} passed={passed} cost={'n/a' if r['cost_usd'] is None else r['cost_usd']} subagents={r['subagents']}\n")

    outcome = run_eval(EvalOptions(
        tasks=tasks, arms=a.arms, trials=a.trials, source_dir=source_dir, claude_bin=a.claude_bin, model=a.model, max_budget_usd=a.max_budget_usd, max_turns=a.max_turns,
        total_budget_usd=a.total_budget_usd, out_dir=out_dir, base_env=env, skills_installer=a.skills_installer, keep_workspaces=a.keep_workspaces, install_odd=install, on_record=on_record,
    ))
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write(render_report(outcome["records"], outcome))
    stopped = f"; STOPPED: {outcome['stopped']['reason']}" if outcome["stopped"] else ""
    write(f"{len(outcome['records'])}/{outcome['planned']} runs, {outcome['spent_usd']:.2f} USD{stopped}\nReport: {os.path.join(out_dir, 'report.md')}\n")
    return 0


def main_argv(argv: list[str]) -> int:
    """Entry of `python -m bench eval`: `--help` exits 0; a usage or setup error exits 2 as `eval: <message>`."""
    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0
    try:
        return main(argv)
    except ValueError as e:
        sys.stderr.write(f"eval: {e}\n")
        return 2
    except RuntimeError as e:
        sys.stderr.write(f"eval: {e}\n")
        return 2
