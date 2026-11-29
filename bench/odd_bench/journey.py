"""Journey interface and runner: sandbox per journey, steps executed in order, metrics derived from what the harness observes.

Metric events a subject reports for one step (dicts with a `kind`): `human_prompt` {text}, `command`, `block` {class}, `recovery`,
`model_run` and `git_subprocess` (only for what the sandbox PATH shims cannot see; odd reports none), `surface` {bytes}, `latency`
{op, ms}, and `not_comparable` {reason} (the row's numbers must not be compared with the other subject's; not a friction event).

A step outcome is `{"ok": bool, "block"?: class, "observed"?: projection, "events"?: [...]}`."""
import json
import os
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .compare import same_json
from .mcp_client import mcp_operation
from .metrics import add_block, empty_blocks, empty_metric_set, measured, proxy, summarize_latency
from .process import ProcessResult, run_process
from .sandbox import Sandbox, create_sandbox

DEFAULT_DEADLINE_MS = 60_000


def odd_commands() -> "OddCommands":
    """The odd-claude surface the odd subject drives, as black-box command lines: `odd-claude mcp review`, `odd-claude hook <Event>`, `odd-claude review-mode`.
    The entry point is the `odd_claude.cli.main` module of the interpreter running the bench, so no installed script or payload path is needed."""
    base = [sys.executable, "-m", "odd_claude.cli.main"]
    return OddCommands(server=[*base, "mcp", "review"], hook=[*base, "hook"], review_mode=[*base, "review-mode"])


@dataclass
class OddCommands:
    server: list[str]
    hook: list[str]  # append the event name
    review_mode: list[str]


class UnsupportedError(Exception):
    """Thrown by a subject mid-journey when the product cannot express what the step asks; the row becomes `unsupported`, never `failed`."""


@dataclass
class Step:
    name: str
    actor: str  # `human` steps count as human prompts; `agent` steps count as commands; `events` steps count only what their events report
    run: Callable[["JourneyEnv"], dict[str, Any]]
    human_text: str | None = None  # text the human types on a human step (manual_tokens proxy)


@dataclass
class Journey:
    id: str
    description: str
    steps: list[Step]
    expected: dict[str, Any]  # expected outcome projection, compared by deep equality with the merged `observed` of all steps
    ref_id: str | None = None  # closest upstream journey id, for traceability only
    needs_origin: bool = False
    deadline_ms: float | None = None  # the journey as a whole must finish within it, and it is the longest any single process may run
    unsupported: str | None = None  # set when the subject cannot express this journey: the row is `unsupported` with this reason and nothing runs
    setup: Callable[["JourneyEnv"], None] | None = None


class _Counters:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.surface = 0
        self.latency: dict[str, list[float]] = {}

    def sample(self, op: str, ms: float) -> None:
        with self.lock:
            self.latency.setdefault(op, []).append(ms)

    def see(self, text: str) -> None:
        with self.lock:
            self.surface += len(text.encode("utf-8"))


class JourneyEnv:
    """What a step may use. Every operation is refused once the journey is over (deadline or failure), and kills what is in flight."""

    def __init__(self, sandbox: Sandbox, commands: OddCommands, counters: _Counters, cancel: threading.Event, deadline_ms: float) -> None:
        self.sandbox, self.commands, self._c, self._cancel, self._deadline = sandbox, commands, counters, cancel, deadline_ms

    def see(self, text: str) -> None:
        """Records text the agent/human is shown (counts toward human_surface_bytes)."""
        self._c.see(text)

    def mcp_call(self, tool: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """One MCP tool call on a fresh server process; its text is surfaced and its latency recorded as `mcp.<tool>`."""
        r = mcp_operation(self.commands.server, {"method": "tools/call", "params": {"name": tool, "arguments": dict(args or {})}}, cwd=self.sandbox.repo, env=self.sandbox.env, deadline_ms=self._deadline, cancel=self._cancel)
        self._c.sample(f"mcp.{tool}", r.ms)
        self._c.see(r.text)
        try:
            parsed = json.loads(r.text)
        except ValueError:
            parsed = None
        return {"text": r.text, "is_error": r.is_error, "json": parsed}

    def mcp_tools(self) -> list[str]:
        """One tools/list on a fresh server process; latency `mcp.tools_list`, nothing is surfaced to the human."""
        r = mcp_operation(self.commands.server, {"method": "tools/list"}, cwd=self.sandbox.repo, env=self.sandbox.env, deadline_ms=self._deadline, cancel=self._cancel)
        self._c.sample("mcp.tools_list", r.ms)
        return [t["name"] for t in (r.result or {}).get("tools", [])]

    def run_hook(self, name: str, command: str, args: Sequence[str], stdin: str | None = None) -> ProcessResult:
        """One hook/CLI process; stdout is surfaced and latency recorded as `hook.<name>`."""
        r = run_process(command, args, cwd=self.sandbox.repo, env=self.sandbox.env, deadline_ms=self._deadline, cancel=self._cancel, stdin=stdin or "")
        self._c.sample(f"hook.{name}", r.ms)
        self._c.see(r.stdout)
        return r

    def run_cli(self, name: str, command: str, args: Sequence[str], stdin: str | None = None, env: Mapping[str, str] | None = None) -> ProcessResult:
        """One command-line process (a subject's own CLI, `git`): stdout and stderr are surfaced and latency recorded as `cli.<name>`. `env` replaces the sandbox env."""
        r = run_process(command, args, cwd=self.sandbox.repo, env=env if env is not None else self.sandbox.env, deadline_ms=self._deadline, cancel=self._cancel, stdin=stdin or "")
        self._c.sample(f"cli.{name}", r.ms)
        self._c.see(r.stdout + r.stderr)
        return r


def _utf8(s: str) -> int:
    return len(s.encode("utf-8"))


def run_journey(journey: Journey, commands: OddCommands | None = None) -> dict[str, Any]:
    """Runs one journey in its own sandbox and returns the result row (the shared row plus `ref_id` when the journey traces to an upstream one)."""
    trace = {"ref_id": journey.ref_id} if journey.ref_id is not None else {}
    if journey.unsupported is not None:
        return {"id": journey.id, **trace, "status": "unsupported", "outcome": None, "metrics": None, "reason": journey.unsupported}
    deadline_ms = journey.deadline_ms if journey.deadline_ms is not None else DEFAULT_DEADLINE_MS
    try:
        sandbox = create_sandbox(origin=journey.needs_origin)
    except Exception as e:  # noqa: BLE001
        return {"id": journey.id, **trace, "status": "failed", "outcome": {}, "metrics": empty_metric_set(), "reason": f"sandbox setup failed: {e}"}
    counters = _Counters()
    cancel = threading.Event()  # set once the journey is over (deadline or failure): operations are refused and in-flight ones are killed, so a late step changes nothing
    env = JourneyEnv(sandbox, commands or odd_commands(), counters, cancel, deadline_ms)
    acc = {"prompts": 0, "manual_bytes": 0, "commands": 0, "recoveries": 0, "extra_model_runs": 0, "extra_git": 0}
    blocks = empty_blocks()
    observed: dict[str, Any] = {}
    not_comparable: list[str] = []
    failure: str | None = None
    unsupported: str | None = None
    errors: list[BaseException] = []

    def body() -> None:
        previous_blocked = False
        try:
            for step in journey.steps:
                with counters.lock:
                    if cancel.is_set():
                        return
                    if step.actor == "human":
                        acc["prompts"] += 1
                        acc["manual_bytes"] += _utf8(step.human_text or "")
                    elif step.actor == "agent":
                        acc["commands"] += 1
                out = step.run(env)
                with counters.lock:
                    if cancel.is_set():
                        return
                    step_blocks = [out["block"]] if out.get("block") else []
                    for ev in out.get("events") or []:
                        k = ev["kind"]
                        if k == "human_prompt":
                            acc["prompts"] += 1
                            acc["manual_bytes"] += _utf8(ev["text"])
                        elif k == "command":
                            acc["commands"] += 1
                        elif k == "block":
                            step_blocks.append(ev["class"])
                        elif k == "recovery":
                            acc["recoveries"] += 1
                        elif k == "model_run":
                            acc["extra_model_runs"] += 1
                        elif k == "git_subprocess":
                            acc["extra_git"] += 1
                        elif k == "surface":
                            counters.surface += ev["bytes"]
                        elif k == "not_comparable":
                            if ev["reason"] not in not_comparable:
                                not_comparable.append(ev["reason"])
                        else:
                            counters.latency.setdefault(ev["op"], []).append(ev["ms"])
                    for cls in step_blocks:
                        add_block(blocks, cls)
                    if not out["ok"] and not step_blocks:
                        raise RuntimeError(f'step "{step.name}" reported ok:false without a block class')
                    if previous_blocked and out["ok"] and not step_blocks:
                        acc["recoveries"] += 1
                    previous_blocked = bool(step_blocks)
                    observed.update(out.get("observed") or {})
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    try:
        if journey.setup is not None:
            journey.setup(env)
        sandbox.reset_counters()
        with counters.lock:
            counters.surface = 0
            counters.latency.clear()
        worker = threading.Thread(target=body, daemon=True)
        worker.start()
        worker.join(deadline_ms / 1000)
        if worker.is_alive():
            failure = f"journey deadline exceeded after {deadline_ms:g}ms"
        elif errors:
            e = errors[0]
            if isinstance(e, UnsupportedError):
                unsupported = str(e)
            else:
                failure = str(e) or type(e).__name__
    except Exception as e:  # noqa: BLE001
        if isinstance(e, UnsupportedError):
            unsupported = str(e)
        else:
            failure = str(e) or type(e).__name__
    finally:
        cancel.set()
    with counters.lock:  # the late body (if any) is refused from here on; snapshot what counts
        metrics = empty_metric_set()
        metrics["human_prompts"] = measured(acc["prompts"])
        metrics["manual_tokens"] = proxy(-(-acc["manual_bytes"] // 4), "ceil(bytes/4) of human step text")
        metrics["commands_to_completion"] = measured(acc["commands"])
        metrics["blocks"] = {"value": dict(blocks), "derivation": "measured"}
        metrics["recovery_round_trips"] = measured(acc["recoveries"])
        metrics["model_runs"] = measured(sandbox.count_model_runs() + acc["extra_model_runs"])
        metrics["human_surface_bytes"] = measured(counters.surface)
        metrics["git_subprocesses"] = measured(sandbox.count_git() + acc["extra_git"])
        for op, xs in counters.latency.items():
            metrics["latency"][op] = summarize_latency(xs)
        final_observed = dict(observed)
        marks = list(not_comparable)
    root = sandbox.root
    sandbox.cleanup()
    if os.path.exists(root) and failure is None:
        failure = "sandbox cleanup failed"
    if unsupported is not None and failure is None:
        return {"id": journey.id, **trace, "status": "unsupported", "outcome": None, "metrics": None, "reason": unsupported}
    if failure is None and not same_json(final_observed, journey.expected):
        failure = f"outcome projection differs from expected: {json.dumps(final_observed)}"
    return {"id": journey.id, **trace, "status": "passed" if failure is None else "failed", "outcome": final_observed, "metrics": metrics, **({"reason": failure} if failure is not None else {}), **({"not_comparable": marks} if marks else {})}


# ---------------------------------------------------------------------------------------------------------------------------
# Subject-neutral step model. A journey is data: a fixture and abstract steps with the normalized facts each must produce.
# A `Subject` (odd, or the upstream CLI oracle) executes the steps and normalizes what it saw, so the same journey runs
# against both and only normalized projections (never bytes, hashes or ids) are compared.
#
# StepSpec kinds (dicts): assess{target?}, inspect, status{target?}, start{consent: relay|granted|declined, target?, lenses?},
# answerConsent{answer}, captureAll{verdict: approve|findings}, resume, correct{edit: fix|noop|drift}, commit, acknowledge,
# gateCheck{command: push|prOpen}, stopHook{session?}, modeSet{mode: on|off, scope: global|clone}.
# Target is `workspace` or `committed`.
#
# NormalizedFacts keys: outcome, risk, state, lenses, next, gate, reason, mode, lineages (absent = "not part of this step's projection").
# FixtureSpec keys: change (none|low|medium|high), placement?, extraWorkspace?, origin?, rdd?.
# ---------------------------------------------------------------------------------------------------------------------------

STEP_KINDS = ("assess", "inspect", "status", "start", "answerConsent", "captureAll", "resume", "correct", "commit", "acknowledge", "gateCheck", "stopHook", "modeSet")


@dataclass
class Observation:
    facts: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)


class SubjectSession(Protocol):
    def exec(self, step: dict[str, Any]) -> Observation: ...


class Subject(Protocol):
    name: str

    def unsupported(self, d: "JourneyDef") -> str | None:
        """Why this subject cannot express the journey at all, or None. Checked before anything runs."""
        ...

    def expected(self, d: "JourneyDef") -> dict[str, Any] | None:
        """The projection this subject is expected to produce when its product legitimately differs from the shared expectation (None: the shared one)."""
        ...

    def open(self, env: JourneyEnv, fixture: dict[str, Any]) -> SubjectSession:
        """Applies the fixture inside the sandbox and returns the session that executes steps. Runs before counters reset."""
        ...


@dataclass
class JourneyDef:
    """A journey as data; `to_journey` binds it to a subject."""

    id: str
    description: str
    fixture: dict[str, Any]
    steps: list[dict[str, Any]]  # each {"do": StepSpec, "expect": NormalizedFacts}
    ref_id: str | None = None
    deadline_ms: float | None = None


def expected_projection(d: JourneyDef) -> dict[str, Any]:
    """The projection of a journey: one normalized entry per step, in order."""
    return {"steps": [{"step": s["do"]["kind"], **s["expect"]} for s in d.steps]}


def to_journey(d: JourneyDef, subject: Subject) -> Journey:
    """Binds an abstract journey to a subject: the runner then accounts friction from the events the subject reports."""
    sessions: dict[str, SubjectSession] = {}
    seen: dict[str, list[dict[str, Any]]] = {}
    unsupported = subject.unsupported(d) if hasattr(subject, "unsupported") else None
    expected = (subject.expected(d) if hasattr(subject, "expected") else None) or expected_projection(d)

    def setup(env: JourneyEnv) -> None:
        sessions[env.sandbox.root] = subject.open(env, d.fixture)
        seen[env.sandbox.root] = []

    def make_step(i: int, s: dict[str, Any]) -> Step:
        def run(env: JourneyEnv) -> dict[str, Any]:
            session = sessions.get(env.sandbox.root)
            if session is None:
                raise RuntimeError("journey session was not opened")
            obs = session.exec(s["do"])
            lst = seen[env.sandbox.root]
            lst.append({"step": s["do"]["kind"], **obs.facts})
            return {"ok": True, "observed": {"steps": list(lst)}, "events": obs.events}

        return Step(name=f"{i + 1}. {s['do']['kind']}", actor="events", run=run)

    return Journey(id=d.id, ref_id=d.ref_id, description=d.description, needs_origin=d.fixture.get("origin") is True, unsupported=unsupported, deadline_ms=d.deadline_ms, expected=expected, setup=setup, steps=[make_step(i, s) for i, s in enumerate(d.steps)])
