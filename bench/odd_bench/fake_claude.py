"""The fake `claude` of the sandbox: counts its run, then synthesizes the reviewer result the stdin prompt asks for, from the verdict plan: no
model, no network. It answers two prompt dialects: odd's (role line plus an echo line it repeats verbatim) and the upstream CLI's (binding
line, or the refuter and validator requests, answered with their request hashes). Any other prompt gets a canned line.

Stdlib only: it runs as a child of the sandbox (`sandbox.install_reviewer_shim` writes a launcher that imports this module)."""
import json
import re
import sys
from typing import Any


def _dump(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"))


def _load_plan(plan_file: str) -> dict[str, Any]:
    try:
        with open(plan_file, encoding="utf-8") as f:
            plan = json.load(f)
        return plan if isinstance(plan, dict) else {}
    except (OSError, ValueError):
        return {}


def _provider(prompt: str, plan_file: str) -> str:
    plan = _load_plan(plan_file)

    def line(prefix: str) -> Any:
        for x in prompt.split("\n"):
            if x.startswith(prefix + " "):
                return json.loads(x[len(prefix) + 1 :])
        return None

    def request() -> Any:
        m = re.search(r"\nInput:\n(\{.*\})", prompt)
        assert m is not None
        return json.loads(m.group(1))

    if prompt.startswith("GENTLE_AI_REVIEW_BINDING "):
        binding = line("GENTLE_AI_REVIEW_BINDING")
        context = line("GENTLE_AI_REVIEW_CONTEXT") or {}
        lens = re.sub(r"^review-", "", str(binding["lens"]))
        result = {"subject_hash": binding["subject_hash"], "inspection": {"status": "completed", "paths": [e["path"] for e in context.get("changed_path_manifest") or []]}, "findings": (plan.get("findings") or {}).get(lens) or [], "evidence": ["reviewed the complete candidate scope"]}
    elif "review-provider-refuter-request/v1" in prompt:
        inp = request()
        result = {"refuter_request_hash": inp["request_hash"], "results": [{"finding_id": c["finding_id"], "outcome": "corroborated", "proof_refs": ["the finding still holds"]} for c in inp["claims"]]}
    else:
        inp = request()["validation_request"]
        ok = plan.get("validatorPasses") is not False
        result = {"targeted_validation_request_hash": inp["request_hash"], "correction_target_identity": inp["correction_target_identity"], "original_criteria": {"passed": ok, "evidence": ["the original criteria now pass" if ok else "the original criteria still fail"]}, "correction_regression": {"passed": True, "evidence": ["no regression observed"]}, "follow_ups": []}
    return _dump(result) + "\n"


def answer(stdin: str, plan_file: str) -> str:
    if stdin.startswith("GENTLE_AI_REVIEW_BINDING ") or "read-only targeted fix validator" in stdin or "review-provider-refuter-request/v1" in stdin:
        return _provider(stdin, plan_file)
    head = re.search(r"Role: (\w+)(?:, lens: (\w+))?\.", stdin)
    echo_line = re.search(r"Echo these fields verbatim in the result: (\{.*\})", stdin)
    if not head or not echo_line:
        return "odd-bench fake claude: no model was run\n"
    plan = _load_plan(plan_file)

    def section(name: str) -> str:
        m = re.search(r"<<<ODD-DATA-\w+ " + name + r">>>\n([\s\S]*?)\n<<<END-ODD-DATA-\w+ " + name + ">>>", stdin)
        return m.group(1) if m else ""

    echo = json.loads(echo_line.group(1))
    role = head.group(1)
    if role == "lens":
        result = {**echo, "inspection": {"status": "completed", "paths": section("changed-path-manifest").split("\n")}, "findings": (plan.get("findings") or {}).get(head.group(2)) or [], "evidence": ["reviewed the complete candidate scope"]}
    elif role == "refuter":
        ids = [f["id"] for f in json.loads(section("findings"))]
        result = {**echo, "results": [{"finding_id": i, "outcome": "corroborated", "proof_refs": ["the finding still holds"]} for i in ids]}
    else:
        ok = plan.get("validatorPasses") is not False
        result = {**echo, "original_criteria": {"passed": ok, "evidence": ["the original criteria now pass" if ok else "the original criteria still fail"]}, "correction_regression": {"passed": True, "evidence": ["no regression observed"]}, "follow_ups": []}
    return "```json\n" + _dump(result) + "\n```\n"


def main(log_file: str, plan_file: str) -> int:
    with open(log_file, "a", encoding="utf-8") as f:
        f.write("claude\n")
    sys.stdout.write(answer(sys.stdin.read(), plan_file))
    return 0
