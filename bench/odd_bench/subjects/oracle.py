"""The oracle subject: the SAME abstract journeys, executed against the upstream `gentle-ai` binary instead of odd-claude.
Every operation is one fresh process of the binary, inside the journey sandbox, and the answers are normalized to the same facts
and metric events the odd subject reports (see the accounting conventions in docs/bench.md):
 - the human is asked exactly where the product asks (the consent question); the oracle has no reviewer cost forecast to approve,
 - denials, reminders and typed refusals are `in_band` blocks (each names the route forward),
 - model runs are observed on the sandbox PATH: the binary runs its reviewers through the fake `claude` (no model, no network),
 - git subprocesses are observed on the sandbox PATH (the binary shells out to git through it).
Isolation: the binary only ever sees the sandbox env (own HOME and XDG dirs; its own state lives in `$HOME/.gentle-ai`), and
telemetry is switched off with the product's own kill switches (see `oracle_env`). Nothing else of the product is read or written."""
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..journey import JourneyDef, JourneyEnv, Observation
from ..journeys.fixtures import apply_edit, apply_fixture
from ..process import run_process
from ..sandbox import create_sandbox
from .odd import HUMAN_TEXT, SEVERE

# The oracle binary (upstream 4.6.0, older than the 08317b9 sources the journeys were ported from). Override with ODD_BENCH_ORACLE_BIN.
ORACLE_DEFAULT_BINARY = str(Path.home() / ".local/share/odd-claude-oracle/gentle-ai-4.6.0/bin/gentle-ai")


def oracle_binary_path() -> str:
    return os.environ.get("ODD_BENCH_ORACLE_BIN") or ORACLE_DEFAULT_BINARY


def oracle_available() -> bool:
    return os.path.exists(oracle_binary_path())


CONTRACT = "gentle-ai.review-integration/v2"
AGENT = "claude-code"


def oracle_env(base: Mapping[str, str]) -> dict[str, str]:
    """The environment the binary runs in: the sandbox env (built from scratch, own HOME/XDG/CLAUDE_* dirs) plus the product's switches.
    Where the product keeps its own state: `$HOME/.gentle-ai` (state, stop-hook sessions) and `<repo>/.git/gentle-ai` (review authority),
    both inside the sandbox. Telemetry: the product sends nothing when DO_NOT_TRACK is set (first kill switch in its precedence order),
    GENTLE_AI_TELEMETRY=0 is the second, and the collector endpoint is pointed at a closed loopback port as a last guard, so that
    even a switch that failed could reach no real server. The review commands never contact the network otherwise."""
    return {**base, "USERPROFILE": base.get("HOME", ""), "DO_NOT_TRACK": "1", "GENTLE_AI_TELEMETRY": "0", "GENTLE_AI_TELEMETRY_ENDPOINT": "http://127.0.0.1:9/v1/events", "NO_COLOR": "1", "TERM": "dumb", "GIT_TERMINAL_PROMPT": "0"}


def capture_oracle_version(binary: str | None = None) -> str:
    """`gentle-ai version` printed in an isolated sandbox env, e.g. `4.6.0`. Raises when the binary does not answer."""
    sb = create_sandbox()
    try:
        r = run_process(binary or oracle_binary_path(), ["version"], cwd=sb.repo, env=oracle_env(sb.env), deadline_ms=20_000)
        m = re.match(r"^gentle-ai (\S+)", r.stdout.strip())
        if r.code != 0 or m is None:
            raise RuntimeError(f"oracle binary did not report a version: exit {r.code} {r.stdout}{r.stderr}")
        return m.group(1)
    finally:
        sb.cleanup()


# ---------------------------------------------------------------------------------------------------------------------------
# Mapping table: upstream vocabulary -> odd vocabulary. One row per upstream value; the comment says why the two are the same thing.
# An upstream value without a row is an error, never a guess (it is how version skew shows up).
# ---------------------------------------------------------------------------------------------------------------------------

MAPPING: list[dict[str, str]] = [
    # assess --json `risk`: documentation-only changes are "passive"; odd calls that tier low.
    {"kind": "risk", "upstream": "passive", "odd": "low", "comment": "documentation-only change: no lens, closed at start"},
    # assess --json `risk`: any other executable change outside the high-risk paths is the medium tier (one lens), same name as odd's.
    {"kind": "risk", "upstream": "medium", "odd": "medium", "comment": "plain executable change: one consolidated lens"},
    # assess --json `risk`: high-risk paths (auth, ...) review with the four-lens group, like odd's high tier.
    {"kind": "risk", "upstream": "high", "odd": "high", "comment": "four-lens group"},
    # review start `action` for a consent relay that needs no question: the review was closed on the spot (low risk) and carries its acknowledgement.
    {"kind": "start", "upstream": "closed", "odd": "closed", "comment": "closed at start with an acknowledgement"},
    # review start `action` for the blocking consent question the human must answer.
    {"kind": "start", "upstream": "consent_required", "odd": "consent_required", "comment": "the human is asked before any reviewer runs"},
    # review start `action` after the human granted: a lineage exists in `reviewing`; odd calls this `consented`.
    {"kind": "start", "upstream": "created", "odd": "consented", "comment": "granted consent created the review"},
    # review start `action` after the human declined: nothing is created (the decline binds that one candidate only).
    {"kind": "start", "upstream": "declined", "odd": "declined", "comment": "declined consent creates nothing"},
    # last-event closure `state` of the final reviewer or validator capture: approved, with the one-shot acknowledgement.
    {"kind": "capture", "upstream": "approved", "odd": "approved", "comment": "the last capture closed the review approved"},
    # last-event closure `state` when a candidate-caused severe finding needs one bounded correction.
    {"kind": "capture", "upstream": "correction_required", "odd": "correction_required", "comment": "a severe finding sends the review to correction"},
    # last-event closure `state` when the bounded correction was spent without an approval.
    {"kind": "capture", "upstream": "escalated", "odd": "escalated", "comment": "no correction budget left: the human decides"},
    # status next_transition execute review.start: the product offers a (consent-relayed) start, odd's `start`.
    {"kind": "next", "upstream": "execute:review.start", "odd": "start", "comment": "fresh candidate ready for review"},
    # status next_transition execute review.acknowledge-approved: the approved review waits for its acknowledgement.
    {"kind": "next", "upstream": "execute:review.acknowledge-approved", "odd": "acknowledge", "comment": "approved, acknowledgement pending"},
    # status next_transition execute review.validate: a delivery gate validation is offered.
    {"kind": "next", "upstream": "execute:review.validate", "odd": "validate", "comment": "gate validation"},
    # status next_transition collect (reviewer results, correction plan, validator): the product waits for results to be collected.
    {"kind": "next", "upstream": "collect", "odd": "collect", "comment": "results to collect"},
    # status next_transition stop: the product offers nothing (an own typed reason says why); odd's `stop`.
    {"kind": "next", "upstream": "stop", "odd": "stop", "comment": "nothing to offer"},
    # failure code of a consent answer or a start bound to a candidate that moved since the human saw it: odd's binding drift.
    {"kind": "refusal", "upstream": "stale_target_identity", "odd": "binding_drift", "comment": "the answer is bound to the candidate the human saw, not the one on disk now"},
    # stop reason of the correction status when the plan is captured but the candidate did not change: odd refuses the hand-back as an unchanged candidate.
    {"kind": "refusal", "upstream": "corrected_candidate_unavailable", "odd": "unchanged_candidate", "comment": "no corrected candidate to validate"},
    # gate result `delivery` while RDD is on: the gate never decides; repository policy does. It never vetoes, so odd's `allow`.
    {"kind": "gate", "upstream": "unmanaged", "odd": "allow", "comment": "non-deciding gate: no veto"},
    # gate result `delivery` while RDD is off: same, the kill switch defers to ordinary repository policy.
    {"kind": "gate", "upstream": "disabled/unmanaged", "odd": "allow", "comment": "kill switch on: no veto"},
    # stop-hook `decision` block: the agent is reminded to run the status preflight; odd's `remind`.
    {"kind": "reminder", "upstream": "block", "odd": "remind", "comment": "unreviewed candidate reminder"},
    # stop-hook empty output: the hook stays silent.
    {"kind": "reminder", "upstream": "", "odd": "silent", "comment": "nothing to say"},
]


def map_value(kind: str, upstream: str) -> str:
    """The odd-vocabulary value of an upstream one; raises when the table has no row for it."""
    row = next((r for r in MAPPING if r["kind"] == kind and r["upstream"] == upstream), None)
    if row is None:
        raise ValueError(f"oracle mapping has no {kind} row for {json.dumps(upstream)} (version skew?)")
    return row["odd"]


def refusal_reason(code: str) -> str:
    """The odd-vocabulary refusal reason of an upstream failure; unknown typed codes keep their own name (prefixed) so they are visible, never silent."""
    row = next((r for r in MAPPING if r["kind"] == "refusal" and r["upstream"] == code), None)
    return row["odd"] if row else f"oracle:{code}"


def oracle_unsupported_reason(d: JourneyDef) -> str | None:
    """Why the oracle cannot express a journey at all (None: it can). Evidence for each reason is pinned in the specs."""
    if any(s["expect"].get("gate") == "deny" for s in d.steps):
        return "4.6.0 `review validate --gate` is non-deciding: for every candidate it reports delivery=unmanaged (allowed=false, repository policy decides), so the product has no delivery denial to compare"
    return None


# Where the product legitimately behaves differently from the shared expectation (found by running the journey against the binary and
# kept as the oracle's own expected step, so a change of the oracle's behavior is still caught). Each is a finding, not a failure.
DIVERGENCES: list[dict[str, Any]] = [
    # The decline binds the one candidate and persists nothing, so the status offers the start again; odd records the decline and offers nothing.
    {"journey": "consent-declined-creates-no-review", "step": 3, "facts": {"outcome": "status", "next": "start", "state": "none"}, "comment": "a decline persists nothing"},
    # The product has no pending-correction guard on a direct start: for the changed candidate it asks consent anew (the pending review stays in its inventory).
    {"journey": "duplicate-start-guard-during-correction", "step": 3, "facts": {"outcome": "consent_required", "risk": "high", "state": "none"}, "comment": "no duplicate-start guard"},
    # Reviewers read the frozen candidate trees, never the live worktree, so a change after consent does not refuse the run: the review closes on the frozen candidate.
    {"journey": "binding-drift-mid-run", "step": 2, "facts": {"outcome": "closed", "state": "burned", "lenses": 1}, "comment": "frozen candidate review ignores later drift"},
]


def oracle_expected(d: JourneyDef) -> dict[str, Any]:
    """The oracle's expected projection: the shared one, with the product default RDD mode (on) and the divergences above."""
    steps = []
    for i, s in enumerate(d.steps):
        own = next((x for x in DIVERGENCES if x["journey"] == d.id and x["step"] == i), None)
        if own is not None:
            steps.append({"step": s["do"]["kind"], **own["facts"]})
            continue
        # The product starts with receipt-driven development on (odd: off); a journey that neither sets it in the fixture nor switches it keeps the product's default.
        mode_touched = any(p["do"]["kind"] == "modeSet" for p in d.steps[:i])
        if s["do"]["kind"] == "inspect" and d.fixture.get("rdd") is None and not mode_touched and s["expect"].get("mode") == "off":
            steps.append({"step": s["do"]["kind"], **s["expect"], "mode": "on"})
        else:
            steps.append({"step": s["do"]["kind"], **s["expect"]})
    return {"steps": steps}


def invocation_args(invocation: str) -> list[str]:
    """Splits a printed shell invocation (`gentle-ai review start --a 'b c'`) into its arguments after the program name."""
    tokens: list[str] = []
    cur, quoted, any_ = "", False, False
    i = 0
    while i < len(invocation):
        ch = invocation[i]
        if quoted:
            if ch == "'":
                quoted = False
            else:
                cur += ch
        elif ch == "'":
            quoted, any_ = True, True
        elif ch == "\\" and i + 1 < len(invocation):
            i += 1
            cur += invocation[i]
        elif ch == " ":
            if cur != "" or any_:
                tokens.append(cur)
            cur, any_ = "", False
        else:
            cur += ch
        i += 1
    if cur != "" or any_:
        tokens.append(cur)
    return tokens[1:]


# Why a row whose gate reported `delivery=unmanaged` is excluded from the comparison.
UNMANAGED_GATE_REASON = "the oracle gate reported delivery=unmanaged: it never decides, so its near-zero cost is no win over a gate that does"


def _token_of(args: list[dict[str, Any]] | None, name: str) -> str | None:
    return next((a.get("value") for a in args or [] if a.get("name") == name), None)


class _Run:
    def __init__(self, code: int | None, text: str, stderr: str, json_: dict[str, Any]) -> None:
        self.code, self.text, self.stderr, self.json = code, text, stderr, json_


class OracleSession:
    def __init__(self, env: JourneyEnv, fixture: dict[str, Any], binary: str) -> None:
        self.env, self.fixture, self.binary = env, fixture, binary
        self.events: list[dict[str, Any]] = []
        self.envelope: dict[str, Any] | None = None
        self.lineage: str | None = None
        self.status_command: list[str] | None = None  # the last status command the product printed for the lineage, verbatim
        self.ack: list[str] | None = None
        self.target = "workspace"
        self.lenses = 0

    def exec(self, step: dict[str, Any]) -> Observation:
        self.events = []
        facts = getattr(self, f"_{step['kind']}")(step)
        return Observation(facts, self.events)

    def _cli(self, args: list[str], stdin: str | None = None) -> _Run:
        op = f"review_{(args[1] if len(args) > 1 else '').replace('-', '_')}" if args and args[0] == "review" else (args[0] if args else "cli")
        r = self.env.run_cli(op, self.binary, args, stdin=stdin, env=oracle_env(self.env.sandbox.env))
        self.events.append({"kind": "command"})
        try:
            j = json.loads(r.stdout)
            j = j if isinstance(j, dict) else {}
        except ValueError:
            j = {}  # a text answer
        return _Run(r.code, r.stdout, r.stderr, j)

    def _block(self, cls: str = "in_band") -> None:
        self.events.append({"kind": "block", "class": cls})

    def _refused(self, reason: str, **extra: Any) -> dict[str, Any]:
        self._block()
        return {"outcome": "refused", "reason": reason, **extra}

    def _failed(self, r: _Run, **extra: Any) -> dict[str, Any]:
        """A typed failure of the product (non-zero exit with a failure envelope): the refusal, named in odd's vocabulary."""
        return self._refused(refusal_reason(str(r.json.get("code") or f"exit_{r.code}")), **extra)

    @staticmethod
    def _target_flags(t: str | None) -> list[str]:
        return ["--base-ref", "origin/main", "--committed-only"] if t == "committed" else []

    def _assess(self, step: dict[str, Any]) -> dict[str, Any]:
        r = self._cli(["review", "assess", "--cwd", self.env.sandbox.repo, "--json", *self._target_flags(step.get("target"))])
        if r.code != 0:
            return self._failed(r)
        if r.json.get("changed_paths") == 0:
            return {"outcome": "not_due"}
        return {"outcome": "assessed", "risk": map_value("risk", str(r.json.get("risk")))}

    def _inspect(self, step: dict[str, Any]) -> dict[str, Any]:
        # The product has no single "inspect" read: the mode and the lineage inventory are two commands.
        mode = self._cli(["review", "mode", "status", "--json", "--cwd", self.env.sandbox.repo])
        inv = self._cli(["review", "status", "--cwd", self.env.sandbox.repo])
        if mode.code != 0:
            return self._failed(mode)
        if inv.code != 0:
            return self._failed(inv)
        return {"outcome": "inspected", "mode": (mode.json.get("status") or {}).get("effective"), "lineages": len(inv.json.get("entries") or [])}

    def _status_run(self, target: str | None, lenses: list[str] | None = None) -> _Run:
        """The status the agent runs next: the printed command for the lineage when one is in flight, else the selectorless preflight."""
        printed = self.status_command
        if printed is not None and self.lineage is not None:
            has_agent = any(a.startswith("--agent") for a in printed)
            return self._cli([*printed, *([] if has_agent else [f"--agent={AGENT}"])])
        lens = ["--lenses", ",".join(lenses), "--lenses-reason", "bench: explicit lens selection"] if lenses is not None else []
        return self._cli(["review", "status", "--cwd", self.env.sandbox.repo, "--contract", CONTRACT, "--agent", AGENT, "--next-transition=true", *self._target_flags(target), *lens])

    @staticmethod
    def _next_of(j: dict[str, Any]) -> str:
        nt = j.get("next_transition") or {}
        if nt.get("kind") == "execute":
            return map_value("next", f"execute:{(nt.get('execute') or {}).get('operation')}")
        return map_value("next", str(nt.get("kind") or "stop"))

    def _status(self, step: dict[str, Any]) -> dict[str, Any]:
        r = self._status_run(step.get("target"))
        if r.code != 0:
            return self._failed(r)
        return {"outcome": "status", "next": self._next_of(r.json), "state": (r.json.get("authority") or {}).get("state") or "none"}

    def _start(self, step: dict[str, Any]) -> dict[str, Any]:
        self.target = step.get("target") or "workspace"
        # The entry rule: the selectorless status first, then exactly the start it prints (carrying the consent relay).
        self.lineage, self.status_command = None, None
        st = self._status_run(self.target, step.get("lenses"))
        if st.code != 0:
            return self._failed(st)
        nt = st.json.get("next_transition") or {}
        if nt.get("kind") != "execute" or (nt.get("execute") or {}).get("operation") != "review.start":
            return self._refused(refusal_reason(str(nt.get("reason_code") or nt.get("kind"))), state=(st.json.get("authority") or {}).get("state") or "none")
        relay = self._cli(invocation_args(str(nt["execute"]["command"])))
        if relay.code != 0:
            return self._failed(relay)
        j = relay.json
        if j.get("action") == "closed":
            self.lineage = j.get("lineage_id")
            ack_args = (j.get("acknowledgement") or {}).get("arguments")
            self.ack = [a["token"] for a in ack_args] if ack_args is not None else None
            return {"outcome": "closed", "risk": j.get("risk_level"), "state": "approved", "lenses": len(j.get("selected_lenses") or [])}
        if j.get("action") != "consent_required":
            return {"outcome": map_value("start", str(j.get("action")))}
        self.envelope = j
        if step["consent"] == "relay":
            return {"outcome": "consent_required", "risk": j.get("risk_level"), "state": "none"}
        return self._answer_with(step["consent"])

    def _answerConsent(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        return self._answer_with(step["answer"])

    def _answer_with(self, answer: str) -> dict[str, Any]:
        """The human's explicit answer, passed exactly as the question's own invocation gave it."""
        envelope = self.envelope
        if envelope is None:
            return {"outcome": "refused", "reason": "no_consent_question"}
        choice = next((c for c in envelope["choices"] if c.get("answer") == answer), None)
        if choice is None:
            return {"outcome": "refused", "reason": "no_such_choice"}
        self.events.append({"kind": "human_prompt", "text": HUMAN_TEXT[answer]})
        r = self._cli(invocation_args(str(choice["invocation"])))
        if r.code != 0:
            return self._failed(r, state="none")
        self.envelope = None
        j = r.json
        if answer == "declined":
            return {"outcome": map_value("start", str(j.get("action"))), "risk": envelope.get("risk_level"), "state": "declined"}
        self.lineage = j.get("lineage_id")
        self.status_command = invocation_args(str(((j.get("next_transition") or {}).get("execute") or {}).get("command")))
        return {"outcome": map_value("start", str(j.get("action"))), "risk": j.get("risk_level"), "state": j.get("state"), "lenses": len(j.get("selected_lenses") or [])}

    def _captureAll(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        return self._capture_all(step["verdict"])

    def _capture_all(self, verdict: str) -> dict[str, Any]:
        if self.lineage is None:
            return {"outcome": "refused", "reason": "no_lineage"}
        self.env.sandbox.set_verdicts({"findings": {"risk": [SEVERE]}, "validatorPasses": False} if verdict == "findings" else {})
        self.lenses = 0
        for _ in range(8):
            st = self._status_run(self.target)
            if st.code != 0:
                return self._failed(st)
            nt = st.json.get("next_transition") or {}
            if nt.get("kind") == "execute" and (nt.get("execute") or {}).get("operation") == "review.acknowledge-approved":
                self.ack = invocation_args(str(nt["execute"]["command"]))[2:]
                return {"outcome": "approved", "state": "approved", "lenses": self.lenses}
            if nt.get("kind") != "collect":
                return {"outcome": "stopped", "lenses": self.lenses}
            for inp in nt["collect"]["inputs"]:
                refused, settled = self._capture(inp)
                if refused is not None:
                    return refused
                if settled is not None:
                    return settled
        return {"outcome": "stopped", "lenses": self.lenses}

    def _capture(self, inp: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Captures one collect input through the binary (it runs the reviewer through the fake claude on the sandbox PATH)."""

        def bound(*names: str) -> list[str]:
            return [x for n in names for x in (f"--{n}", _token_of(inp.get("arguments"), n) or "")]

        cwd = ["--cwd", self.env.sandbox.repo, "--agent", AGENT]
        name = inp.get("name")
        if name == "reviewer_result":
            r = self._cli(["review", "capture-result", *cwd, *bound("repository-context", "expected-revision", "lineage", "target", "lens", "order")])
            if r.code != 0:
                return self._failed(r), None
            self.lenses += 1
        elif name == "provider_targeted_validator":
            r = self._cli(["review", "capture-validation", *cwd, *bound("repository-context", "expected-revision", "lineage", "target", "request-hash"), "--execute=true"])
            if r.code != 0:
                return self._failed(r), None
        elif name == "provider_refuter":
            r = self._cli(["review", "capture-refuter", *cwd, *bound("repository-context", "expected-revision", "lineage", "target"), "--execute=true"])
            if r.code != 0:
                return self._failed(r), None
        else:
            raise RuntimeError(f"oracle: unexpected collect input {name} (version skew?)")
        if r.json.get("schema") != "gentle-ai.review-last-event-closure/v1":
            return None, None
        state = map_value("capture", str(r.json.get("state")))
        if state == "approved":
            self.ack = [a["token"] for a in ((r.json.get("acknowledgement") or {}).get("arguments") or [])]
        cont = (r.json.get("status_continuation") or {}).get("command")
        if cont is not None:
            self.status_command = invocation_args(str(cont))
        return None, {"outcome": state, "state": state, "lenses": self.lenses}

    def _resume(self, step: dict[str, Any]) -> dict[str, Any]:
        """The oracle never runs reviewers by itself in one go: resuming a consented review is capturing every lens, then acknowledging."""
        done = self._capture_all("approve")
        if done["outcome"] != "approved":
            return done
        ack = self._acknowledge({})
        return {"outcome": "closed", "state": "burned", "lenses": done["lenses"]} if ack["outcome"] == "acknowledged" else ack

    def _correct(self, step: dict[str, Any]) -> dict[str, Any]:
        edit = step["edit"]
        if edit == "drift":
            apply_edit(self.env.sandbox, self.fixture, edit)
            return {"outcome": "edited"}
        if self.lineage is None:
            return {"outcome": "refused", "reason": "no_lineage"}
        # The product wants the size of the correction before it is made: capture the plan, then edit, then ask what to validate.
        before = self._status_run(self.target)
        if before.code != 0:
            return self._failed(before)
        inputs = ((before.json.get("next_transition") or {}).get("collect") or {}).get("inputs")
        plan = next((i for i in inputs or [] if i.get("name") == "correction_lines"), None)
        if plan is not None:
            bound = [x for n in ("repository-context", "expected-revision", "lineage", "target", "request-hash") for x in (f"--{n}", _token_of(plan.get("arguments"), n) or "")]
            captured = self._cli(["review", "capture-correction-plan", "--cwd", self.env.sandbox.repo, *bound, "--correction-lines", "1"])
            if captured.code != 0:
                return self._failed(captured)
        apply_edit(self.env.sandbox, self.fixture, edit)
        after = self._status_run(self.target)
        if after.code != 0:
            return self._failed(after)
        nt = after.json.get("next_transition") or {}
        if nt.get("kind") == "collect" and any(i.get("name") == "provider_targeted_validator" for i in nt["collect"]["inputs"]):
            return {"outcome": "forecast", "state": "validating"}
        return self._refused(refusal_reason(str(nt.get("reason_code") or nt.get("kind"))), state=(after.json.get("authority") or {}).get("state") or "none")

    def _commit(self, step: dict[str, Any]) -> dict[str, Any]:
        r = self.env.run_cli("git_commit", "git", ["commit", "-q", "-a", "-m", "bench: commit change"])
        self.events.append({"kind": "command"})
        return {"outcome": "committed"} if r.code == 0 else self._refused("commit_failed")

    def _acknowledge(self, step: dict[str, Any]) -> dict[str, Any]:
        if self.ack is None:
            return {"outcome": "refused", "reason": "no_approved_review"}
        r = self._cli(["review", "acknowledge-approved", *self.ack])
        if r.code != 0:
            return self._failed(r)
        self.ack = None
        return {"outcome": "acknowledged", "state": "burned"}

    def _gateCheck(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        # The delivery command itself is never run or shown to the product: the gate validates the lifecycle gate the command belongs to.
        gate = "pre-push" if step["command"] == "push" else "pre-pr"
        r = self._cli(["review", "validate", "--cwd", self.env.sandbox.repo, "--gate", gate])
        if r.code != 0:
            return self._failed(r)
        decision = map_value("gate", str(r.json.get("delivery")))
        # A gate that only reports `unmanaged` never decides, so its near-zero cost is not a measure of how cheaply it protects: the row is not comparable.
        if "unmanaged" in str(r.json.get("delivery")):
            self.events.append({"kind": "not_comparable", "reason": UNMANAGED_GATE_REASON})
        return {"outcome": decision, "gate": decision}

    def _stopHook(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        payload = json.dumps({"session_id": step.get("session") or "bench-stop", "cwd": self.env.sandbox.repo, "hook_event_name": "Stop", "stop_hook_active": False})
        r = self._cli(["review", "stop-hook", "--agent", AGENT, "--cwd", self.env.sandbox.repo], stdin=payload)
        if r.code != 0:
            return self._failed(r)
        outcome = map_value("reminder", "" if r.text.strip() == "" else str(r.json.get("decision")))
        if outcome == "remind":
            self._block()
        return {"outcome": outcome}

    def _modeSet(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        r = self._cli(["review", "mode", "enable" if step["mode"] == "on" else "disable", "--scope", step["scope"], "--cwd", self.env.sandbox.repo, "--json"])
        if r.code != 0:
            return self._refused("mode_error")
        return {"outcome": "mode_set", "mode": (r.json.get("status") or {}).get("effective")}


class OracleSubject:
    name = "oracle"

    def unsupported(self, d: JourneyDef) -> str | None:
        return oracle_unsupported_reason(d)

    def expected(self, d: JourneyDef) -> dict[str, Any] | None:
        return oracle_expected(d)

    def open(self, env: JourneyEnv, fixture: dict[str, Any]) -> OracleSession:
        binary = oracle_binary_path()
        if not os.path.exists(binary):
            raise FileNotFoundError(f"oracle binary not found: {binary} (set ODD_BENCH_ORACLE_BIN)")
        apply_fixture(env.sandbox, fixture)
        # The product starts with receipt-driven development ON and refuses every review while it is off (rdd_disabled), so a fixture that
        # does not say otherwise keeps the product default; one that does is switched, uncounted (setup).
        if fixture.get("rdd") is not None:
            env.run_cli("review_mode", binary, ["review", "mode", "enable" if fixture["rdd"] == "on" else "disable", "--scope", "global", "--cwd", env.sandbox.repo], env=oracle_env(env.sandbox.env))
        return OracleSession(env, fixture, binary)


oracle_subject = OracleSubject()
