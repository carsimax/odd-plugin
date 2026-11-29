"""The odd subject: executes the abstract steps against odd-claude's real surface, each operation in a fresh process:
 - the review MCP server (`odd-claude mcp review`, one tool call per process),
 - the PreToolUse and Stop hooks (`odd-claude hook <Event>`, JSON on stdin),
 - the review-mode CLI (`odd-claude review-mode ...`).
Reviewer verdicts come from the fake `claude` on the sandbox PATH (synthesized from the sandbox's verdict plan, no model).
Observations are normalized: outcome, state, gate decision, reason class, counts; never bytes, hashes or ids."""
import json
import os
from typing import Any

from ..journey import JourneyEnv, JourneyDef, Observation
from ..journeys.fixtures import apply_edit, apply_fixture

# What the human types on the steps only they can take (feeds manual_tokens).
HUMAN_TEXT = {"granted": "yes, review this change", "declined": "skip this time", "runReviewers": "yes, run the reviewers"}

# Delivery commands are DATA handed to the gate hook as text; nothing here (or anywhere in the bench) executes them.
_GIT = "".join(["g", "it"])
_GH = "".join(["g", "h"])


def delivery_command(kind: str) -> str:
    return " ".join([_GIT, "push", "origin", "main"]) if kind == "push" else " ".join([_GH, "pr", "create", "--base", "main", "--fill"])


# Severe finding the `findings` verdict makes the risk lens report.
SEVERE = {
    "location": "src/auth/login.ts:1",
    "severity": "CRITICAL",
    "claim": "the login path accepts input it never checked",
    "proof_refs": ["src/auth/login.ts:1 reads the user unchecked"],
    "evidence_class": "deterministic",
    "causal_disposition": "introduced",
}


def hook_failure(name: str, r: Any) -> str | None:
    """Why a hook or CLI process did not run cleanly (crash, timeout, kill), or None. A step never reads such a run as allow or silent."""
    if r.timed_out:
        return f"{name} hook timed out"
    if r.code is None:
        return f"{name} hook was killed"
    if r.code != 0:
        return f"{name} hook exited with code {r.code}"
    return None


def parse_invocation(invocation: str) -> dict[str, Any]:
    """The arguments of an invocation string like `review_answer_consent --a-b 'v'`, as the tool's own (snake_case) argument names."""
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
    args: dict[str, str] = {}
    for j in range(1, len(tokens) - 1, 2):
        key = tokens[j].removeprefix("--").replace("-", "_")
        args[key] = tokens[j + 1]
    return {"tool": tokens[0] if tokens else "", "args": args}


def _literal(args: list[dict[str, Any]] | None) -> dict[str, str]:
    """The literal arguments of a status transition: names snake_cased, values as given."""
    return {a["name"].replace("-", "_"): a["value"] for a in args or []}


_REASONS = {"correction_lineage_pending": "correction_pending", "binding_drift": "binding_drift"}


def _reason_of(code: str) -> str:
    return _REASONS.get(code, code)


def _code(j: dict[str, Any]) -> str:
    return (j.get("error") or {}).get("code") or "error"


class OddSession:
    def __init__(self, env: JourneyEnv, fixture: dict[str, Any]) -> None:
        self.env, self.fixture = env, fixture
        self.events: list[dict[str, Any]] = []
        self.envelope: dict[str, Any] | None = None  # the consent question the last `start` relayed
        self.envelope_target = "workspace"
        self.lineage: dict[str, str] | None = None
        self.ack: dict[str, Any] | None = None
        self.validator: dict[str, str] | None = None  # the validator batch a correction forecast issued, waiting for the human to approve its cost

    def exec(self, step: dict[str, Any]) -> Observation:
        self.events = []
        facts = getattr(self, f"_{step['kind']}")(step)
        return Observation(facts, self.events)

    @staticmethod
    def _target_args(t: str | None) -> dict[str, Any]:
        return {"target": "base-diff", "base_ref": "origin/main", "committed_only": True} if t == "committed" else {}

    def _mcp(self, tool: str, args: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
        r = self.env.mcp_call(tool, args or {})
        self.events.append({"kind": "command"})
        j = r["json"]
        return r["is_error"], j if isinstance(j, dict) else {}

    def _block(self, cls: str = "in_band") -> None:
        self.events.append({"kind": "block", "class": cls})

    def _refused(self, reason: str, **extra: Any) -> dict[str, Any]:
        self._block()
        return {"outcome": "refused", "reason": _reason_of(reason), **extra}

    def _assess(self, step: dict[str, Any]) -> dict[str, Any]:
        err, j = self._mcp("review_assess", self._target_args(step.get("target")))
        if err:
            return self._refused(_code(j))
        if j.get("outcome") == "not_due":
            return {"outcome": "not_due"}
        return {"outcome": "assessed", "risk": j.get("risk_level")}

    def _inspect(self, step: dict[str, Any]) -> dict[str, Any]:
        err, j = self._mcp("review_inspect")
        if err:
            return self._refused(_code(j))
        return {"outcome": "inspected", "mode": (j.get("rdd_mode") or {}).get("effective"), "lineages": len(j.get("lineages") or [])}

    def _status(self, step: dict[str, Any]) -> dict[str, Any]:
        err, j = self._mcp("review_status", self._target_args(step.get("target")))
        if err:
            return self._refused(_code(j))
        nt = j.get("next_transition") or {}
        operation = (nt.get("execute") or {}).get("operation")
        ops = {"review.start": "start", "review.acknowledge-approved": "acknowledge", "review.validate": "validate"}
        nxt = "collect" if nt.get("kind") == "collect" else (ops.get(operation or "", "other") if nt.get("kind") == "execute" else "stop")
        return {"outcome": "status", "next": nxt, "state": (j.get("authority") or {}).get("state") or "none"}

    def _start(self, step: dict[str, Any]) -> dict[str, Any]:
        target = step.get("target") or "workspace"
        lens = {"lenses": step["lenses"], "lenses_reason": "bench: explicit lens selection"} if step.get("lenses") is not None else {}
        err, j = self._mcp("review_start", {**self._target_args(target), **lens})
        if err:
            return self._refused(_code(j))
        if j.get("action") == "closed":
            self.lineage = {"id": j["lineage_id"], "target": target}
            self.ack = j.get("acknowledgement")
            return {"outcome": "closed", "risk": j.get("risk_level"), "state": "approved", "lenses": len(j.get("selected_lenses") or [])}
        if j.get("action") != "consent_required":
            return {"outcome": str(j.get("action"))}
        self.envelope, self.envelope_target = j, target
        if step["consent"] == "relay":
            return {"outcome": "consent_required", "risk": j.get("risk_level"), "state": "none"}
        return self._answer_with(step["consent"], target)

    def _answerConsent(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        return self._answer_with(step["answer"], self.envelope_target)

    def _answer_with(self, answer: str, target: str) -> dict[str, Any]:
        """The human's explicit answer to the relayed question, passed exactly as the question's own invocation gave it."""
        envelope = self.envelope
        if envelope is None:
            return {"outcome": "refused", "reason": "no_consent_question"}
        choice = next((c for c in envelope["choices"] if c["answer"] == answer), None)
        if choice is None:
            return {"outcome": "refused", "reason": "no_such_choice"}
        self.events.append({"kind": "human_prompt", "text": HUMAN_TEXT[answer]})
        err, j = self._mcp("review_answer_consent", parse_invocation(choice["invocation"])["args"])
        if err:
            return self._refused(_code(j), state="none")
        self.envelope = None
        if answer == "declined":
            return {"outcome": "declined", "risk": envelope.get("risk_level"), "state": "declined"}
        self.lineage = {"id": j["lineage_id"], "target": target}
        return {"outcome": "consented", "risk": j.get("risk_level"), "state": j.get("state"), "lenses": len(j.get("selected_lenses") or [])}

    def _captureAll(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        lineage = self.lineage
        if lineage is None:
            return {"outcome": "refused", "reason": "no_lineage"}
        self.env.sandbox.set_verdicts({"findings": {"risk": [SEVERE]}, "validatorPasses": False} if step["verdict"] == "findings" else {})
        if self.validator is not None:
            v, self.validator = self.validator, None
            self.events.append({"kind": "human_prompt", "text": HUMAN_TEXT["runReviewers"]})
            err, cap = self._mcp("review_capture", {"lineage_id": lineage["id"], "binding": v["binding"], "reviewer_run_acknowledged": True, "reviewer_run_binding": v["runBinding"]})
            if err:
                return self._refused(_code(cap))
            return self._settled(cap.get("capture") or {}, 0)
        lenses = 0
        for _ in range(6):
            err, st = self._mcp("review_status", self._target_args(lineage["target"]))
            if err:
                return self._refused(_code(st))
            nt = st.get("next_transition") or {}
            if nt.get("kind") == "execute" and (nt.get("execute") or {}).get("operation") == "review.validate":
                err, done = self._mcp(nt["execute"]["command"], _literal(nt["execute"].get("arguments")))
                if err:
                    return self._refused(_code(done))
                if done.get("next") is not None and done.get("next") != "collect":
                    return self._settled(done, lenses)
                continue
            if nt.get("kind") != "collect":
                break
            args = _literal(nt["collect"].get("arguments"))
            err, forecast = self._mcp(nt["collect"]["command"], args)
            if err:
                return self._refused(_code(forecast))
            self.events.append({"kind": "human_prompt", "text": HUMAN_TEXT["runReviewers"]})
            err, cap = self._mcp(nt["collect"]["command"], {**args, "reviewer_run_acknowledged": True, "reviewer_run_binding": forecast.get("reviewer_run_binding")})
            if err:
                return self._refused(_code(cap))
            lenses += len([x for x in forecast.get("reviewers") or [] if x.get("role") == "lens"])
            nxt = (cap.get("capture") or {}).get("next")
            if nxt is not None and nxt != "collect":
                return self._settled(cap.get("capture") or {}, lenses)
        return {"outcome": "stopped", "lenses": lenses}

    def _settled(self, capture: dict[str, Any], lenses: int) -> dict[str, Any]:
        """Normalizes a capture result; an approval carries the one-shot acknowledgement."""
        nxt = capture.get("next")
        if nxt == "approved":
            self.ack = capture.get("acknowledgement")
            return {"outcome": "approved", "state": "approved", "lenses": lenses}
        return {"outcome": nxt, "state": nxt, "lenses": lenses}

    def _resume(self, step: dict[str, Any]) -> dict[str, Any]:
        lineage = self.lineage
        if lineage is None:
            return {"outcome": "refused", "reason": "no_lineage"}
        self.env.sandbox.set_verdicts({})
        args = {"lineage_id": lineage["id"], **self._target_args(lineage["target"])}
        err, forecast = self._mcp("review_run", args)
        if err:
            return self._refused(_code(forecast))
        if forecast.get("outcome") != "forecast":
            return {"outcome": str(forecast.get("outcome"))}
        self.events.append({"kind": "human_prompt", "text": HUMAN_TEXT["runReviewers"]})
        err, done = self._mcp("review_run", {**args, "reviewer_run_acknowledged": True, "reviewer_run_binding": forecast.get("reviewer_run_binding")})
        if err:
            return self._refused(_code(done))
        lenses = len([x for x in forecast.get("reviewers") or [] if x.get("role") == "lens"])
        return {"outcome": "closed", "state": "burned", "lenses": lenses} if done.get("outcome") == "closed" else {"outcome": str(done.get("outcome")), "lenses": lenses}

    def _correct(self, step: dict[str, Any]) -> dict[str, Any]:
        edit = step["edit"]
        apply_edit(self.env.sandbox, self.fixture, edit)
        if edit == "drift":
            return {"outcome": "edited"}
        if self.lineage is None:
            return {"outcome": "refused", "reason": "no_lineage"}
        err, r = self._mcp("review_run", {"lineage_id": self.lineage["id"]})
        if err:
            return self._refused(_code(r))
        if r.get("outcome") == "input-required":
            return self._refused("unchanged_candidate", state="correction_required")
        if r.get("outcome") != "forecast":
            return {"outcome": str(r.get("outcome"))}
        reviewer = r["reviewers"][0]
        self.validator = {"binding": reviewer["binding"], "runBinding": r["reviewer_run_binding"]}
        return {"outcome": "forecast", "state": "validating"}

    def _commit(self, step: dict[str, Any]) -> dict[str, Any]:
        r = self.env.run_hook("git_commit", "git", ["commit", "-q", "-a", "-m", "bench: commit change"])
        self.events.append({"kind": "command"})
        return {"outcome": "committed"} if r.code == 0 else self._refused("commit_failed")

    def _acknowledge(self, step: dict[str, Any]) -> dict[str, Any]:
        if self.ack is None:
            return {"outcome": "refused", "reason": "no_approved_review"}
        err, r = self._mcp("review_acknowledge_approved", self.ack)
        if err:
            return self._refused(_code(r))
        self.ack = None
        return {"outcome": "acknowledged", "state": "burned"} if r.get("outcome") == "acknowledged" else {"outcome": str(r.get("outcome"))}

    def _hook(self, event: str, payload_fields: dict[str, Any]) -> dict[str, Any] | None:
        payload = json.dumps({"hook_event_name": event, "cwd": self.env.sandbox.repo, **payload_fields})
        cmd = self.env.commands.hook
        r = self.env.run_hook("pre_tool_use" if event == "PreToolUse" else "stop", cmd[0], [*cmd[1:], event], payload)
        self.events.append({"kind": "command"})
        failure = hook_failure(event, r)
        if failure is not None:
            raise RuntimeError(failure + (f": {r.stderr.strip()[:200]}" if r.stderr.strip() else ""))
        text = r.stdout.strip()
        if text == "":
            return None
        try:
            return json.loads(text)
        except ValueError:
            raise RuntimeError(f"{event} hook printed non-JSON output: {text[:200]}") from None

    def _gateCheck(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        # The delivery gate is advisory (S4e): a permission decision is a failure. The S6b guard ask on `git push` is a separate mechanism:
        # the gate journeys allow it through the guardrails config (HOME is the sandbox home), and an ask that still arrives fails loudly, never silently.
        guards = os.path.join(self.env.sandbox.home, ".odd-claude")
        os.makedirs(guards, exist_ok=True)
        with open(os.path.join(guards, "runtime-guardrails.json"), "w", encoding="utf-8") as f:
            json.dump({"guardedCommands": {"gitPush": "allow"}}, f)
        out = self._hook("PreToolUse", {"session_id": "bench-gate", "tool_name": "Bash", "tool_input": {"command": delivery_command(step["command"])}})
        decision = ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecision")
        if decision is not None:
            raise RuntimeError(f"the PreToolUse delivery hook returned a permission decision ({decision})")
        return {"outcome": "allow", "gate": "allow"}

    def _stopHook(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        out = self._hook("Stop", {"session_id": step.get("session") or "bench-stop", "stop_hook_active": False})
        if (out or {}).get("decision") == "block":
            self._block()
            return {"outcome": "remind"}
        return {"outcome": "silent"}

    def _modeSet(self, step: dict[str, Any]) -> dict[str, Any]:  # noqa: N802
        verb = "enable" if step["mode"] == "on" else "disable"
        sb = self.env.sandbox
        cmd = self.env.commands.review_mode
        args = [*cmd[1:], verb, *(["--scope", "clone", "--cwd", sb.repo] if step["scope"] == "clone" else []), "--data-dir", sb.data_dir, "--json"]
        r = self.env.run_hook("review_mode", cmd[0], args)
        self.events.append({"kind": "command"})
        if r.timed_out or r.code is None:
            raise RuntimeError(hook_failure("review-mode", r))
        if r.code != 0:
            return self._refused("mode_error")
        return {"outcome": "mode_set", "mode": (json.loads(r.stdout).get("status") or {}).get("effective")}


class OddSubject:
    name = "odd"

    def unsupported(self, d: JourneyDef) -> str | None:
        return None

    def expected(self, d: JourneyDef) -> dict[str, Any] | None:
        return None

    def open(self, env: JourneyEnv, fixture: dict[str, Any]) -> OddSession:
        apply_fixture(env.sandbox, fixture)
        if fixture.get("rdd") in ("on", "off"):  # RDD is on by default (S4b): an "off" journey records it explicitly
            cmd = env.commands.review_mode
            r = env.run_hook("review_mode", cmd[0], [*cmd[1:], "enable" if fixture["rdd"] == "on" else "disable", "--data-dir", env.sandbox.data_dir])
            failure = hook_failure("review-mode setup", r)
            if failure is not None:
                raise RuntimeError(failure)
        return OddSession(env, fixture)


odd_subject = OddSubject()
