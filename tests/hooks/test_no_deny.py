"""Port of v9 lib/no-deny.spec.ts, pointed at the Python hook sources (`src/odd_claude/hooks/*.py`; the TS spec is untouched).
The hook modules construct no deny/ask/block decision, except the RDD Stop settle reminder (`hooks/stop.py`), only while RDD is on.
Upstream parity (S6) restores blocking PreToolUse guards, but they live in `lib/guards/` (tested in tests/hooks/test_guards.py and
tests/lib/guards): `hooks/pre_tool_use.py` only forwards their decision. The delivery check (`review/gate.py`) never denies: it shows one
advisory notice."""
import json
import os
import re
import subprocess
from pathlib import Path

from odd_claude.review.mode import ModeOptions, set_review_mode

from hooks.hookkit import REPO_ROOT, hook
from hooks.stopkit import PKG0

SRC = REPO_ROOT / "src" / "odd_claude"
HOOKS_SRC = SRC / "hooks"
PLUGIN = REPO_ROOT / "payload"
Q = chr(34)
FORBIDDEN = re.compile("|".join([f"{Q}de{'ny'}{Q}", f"{Q}as{'k'}{Q}", "permission" + "Decision", f"{Q}decision{Q}\\s*:\\s*{Q}blo{'ck'}{Q}"]))


def sources():
    return sorted(p for p in HOOKS_SRC.glob("*.py"))


def test_no_source_or_hook_config_returns_or_declares_a_deny_ask_block_decision():
    assert sources()
    for f in [*sources(), PLUGIN / "hooks" / "hooks.json"]:
        assert not FORBIDDEN.search(f.read_text(encoding="utf-8")), str(f)


def test_hooks_json_registers_the_advisory_events_plus_the_delivery_notice():
    cfg = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert sorted(cfg["hooks"]) == ["PostToolUse", "PreToolUse", "SessionEnd", "SessionStart", "Stop", "StopFailure", "SubagentStart", "SubagentStop", "UserPromptSubmit"]
    assert [g.get("matcher") for g in cfg["hooks"]["PreToolUse"]] == ["Bash|Edit|Write|NotebookEdit|Read|Grep|Glob"]


def test_post_tool_use_outputs_are_advisory_only_additional_context_exit_0_never_a_decision(tmp_path):
    tr = tmp_path / "t.jsonl"
    tr.write_text(json.dumps({"message": {"usage": {"input_tokens": 999_999}}}) + "\n")
    for _ in range(6):
        for inp in (
            {"session_id": "s", "tool_name": "Read", "tool_response": "x" * 50_000, "transcript_path": str(tr)},
            {"session_id": "s", "tool_name": "Grep", "tool_response": "x"},
            {"session_id": "s", "tool_name": "Read", "agent_id": "a"},
            {"session_id": "s"},
        ):
            r = hook("PostToolUse", inp, tmp_path)
            assert r.exit_code == 0
            if r.stdout == "":
                continue
            out = json.loads(r.stdout)
            assert list(out) == ["hookSpecificOutput"]
            assert sorted(out["hookSpecificOutput"]) == ["additionalContext", "hookEventName"]
            assert not FORBIDDEN.search(r.stdout)


def test_lifecycle_hook_outputs_never_carry_a_decision_block_or_continue_false(tmp_path):
    forbidden_keys = ["decision", "continue", "stopReason", "permissionDecision", "reason"]
    for event in ("SessionStart", "UserPromptSubmit", "StopFailure", "Stop", "SessionEnd"):
        for err in ("rate_limit", "billing_error", "invalid_request", "unknown"):
            for reason in ("clear", "prompt_input_exit", "other"):
                r = hook(event, {"session_id": "s", "cwd": "/w/p", "prompt": "hola", "error": err, "reason": reason, "stop_hook_active": True}, tmp_path)
                assert r.exit_code == 0, event
                assert not FORBIDDEN.search(r.stdout), event
                if r.stdout == "":
                    continue
                out = json.loads(r.stdout)
                for k in forbidden_keys:
                    assert k not in out, f"{event}: {k}"
                if event in ("Stop", "StopFailure"):
                    assert r.stdout == "", f"{event} output must be empty"


def test_the_delegation_rule_carries_coordinator_mode_is_listed_in_sources_and_claims_no_enforcement():
    text = (PLUGIN / "rules" / "odd-delegation.md").read_text(encoding="utf-8")
    assert "COORDINATOR in full delegation mode" in text
    assert "no hook blocks edits" in text
    assert not re.search(r"harness denies|hook denies|PreToolUse", text, re.I)
    assert re.search(r"rules/odd-delegation\.md .*odd-check: allow", (PLUGIN / "support" / "SOURCES.md").read_text(encoding="utf-8"))


def test_admission_rules_and_the_judgment_day_skill_state_their_rules_without_claiming_a_hook_enforces_them():
    for f in ("rules/odd-delegation.md", "rules/odd-verification.md", "skills/judgment-day/SKILL.md"):
        text = (PLUGIN / f).read_text(encoding="utf-8")
        assert "No hook enforces" in text, f
        assert not re.search(r"hook for this dispatch is planned|Phase 3 hook", text, re.I), f


def test_session_start_carries_only_the_context_and_the_title_sequence(tmp_path):
    r = hook("SessionStart", {"session_id": "s", "source": "startup", "cwd": "/w/p"}, tmp_path)
    assert r.exit_code == 0
    out = json.loads(r.stdout)
    assert sorted(out) == ["hookSpecificOutput", "terminalSequence"]
    assert not FORBIDDEN.search(r.stdout)
    for k in ("decision", "continue", "stopReason", "permissionDecision", "reason"):
        assert k not in out, k


# ---- v2 amendment (S3): the RDD-gated Stop block is the only decision the plugin may emit ----


def due_repo(base: Path):
    d = Path(os.path.realpath(base))
    repo = d / "repo"
    repo.mkdir()
    from hooks.hookkit import git

    git(repo, "init", "-q", "-b", "main")
    (repo / "package.json").write_text(PKG0)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    (repo / "package.json").write_text('{"name":"x","dependencies":{"a":"1.0.0"}}\n')
    return d, repo


def test_only_stop_py_constructs_a_decision_and_it_is_a_block_gated_by_the_rdd_mode():
    owners = [p.name for p in HOOKS_SRC.glob("*.py") if re.search(r"\bdecision\s*[:=]", p.read_text(encoding="utf-8"))]
    assert owners == ["stop.py"]
    text = (HOOKS_SRC / "stop.py").read_text(encoding="utf-8")
    assert len(re.findall(r"\bdecision\s*[:=]", text)) == 1
    assert re.search(r'read_review_mode\(.*\)\["effective"\] != "on":\s*\n\s*return None', text)
    assert not re.search(r"continue\s*[:=]\s*False|stopReason", text)


def test_stop_on_a_due_candidate_is_empty_with_rdd_off_one_block_with_it_on_no_other_event_ever_blocks(tmp_path):
    d, repo = due_repo(tmp_path)
    data = d / "data"

    def stop(session, **extra):
        return hook("Stop", {"session_id": session, "cwd": str(repo), "stop_hook_active": False, **extra}, data)

    def mode(verb):
        set_review_mode(verb, "global", str(repo), ModeOptions(data_dir=str(data)))

    mode("disable")  # explicit: the test must not depend on the RDD default
    assert (stop("s1").exit_code, stop("s1").stdout) == (0, "")
    mode("disable")
    assert stop("s1").stdout == ""
    mode("enable")
    for event in ("SessionStart", "UserPromptSubmit", "StopFailure", "SessionEnd", "SubagentStart", "SubagentStop", "PostToolUse"):
        r = hook(event, {"session_id": "s1", "cwd": str(repo), "prompt": "hola", "error": "unknown", "reason": "other", "tool_name": "Read"}, data)
        assert r.exit_code == 0, event
        if r.stdout == "":
            continue
        out = json.loads(r.stdout)
        for k in ("decision", "continue", "stopReason", "permissionDecision", "reason"):
            assert k not in out, f"{event}: {k}"
    assert stop("s1", stop_hook_active=True).stdout == ""
    r = stop("s1")
    assert r.exit_code == 0
    out = json.loads(r.stdout)
    assert sorted(out) == ["decision", "reason"]
    assert out["decision"] == "block"
    assert stop("s1").stdout == ""
    mode("disable")
    assert stop("s2").stdout == ""


# ---- upstream v5 (S2): the PreToolUse delivery check never denies; it shows one advisory notice ----


def delivery_repo(base: Path):
    from hooks.hookkit import git

    d = Path(os.path.realpath(base))
    repo, origin = d / "repo", d / "origin.git"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "package.json").write_text(PKG0)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(d, "init", "-q", "--bare", "-b", "main", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "package.json").write_text('{"name":"x","dependencies":{"a":"1.0.0"}}\n')
    git(repo, "commit", "-q", "-am", "deps")
    return d, repo


def test_no_source_constructs_a_permission_decision_the_delivery_check_cannot_deny():
    owners = [p.name for p in [*HOOKS_SRC.glob("*.py"), SRC / "review" / "gate.py"] if re.search(r"permission[A-Z]\w*\s*[:=]", p.read_text(encoding="utf-8"))]
    assert owners == []
    text = (HOOKS_SRC / "pre_tool_use.py").read_text(encoding="utf-8")
    assert re.search(r'input\.get\("tool_name"\) != "Bash":\s*\n\s*return None', text)
    assert "pre_tool_output" in text and "guard_decision" in text
    assert not re.search(r"continue\s*[:=]\s*False|stopReason|\bdecision\s*[:=]", text)
    gate = (SRC / "review" / "gate.py").read_text(encoding="utf-8")
    assert re.search(r'read_review_mode\(.*\)\["effective"\] != "on"', gate)
    assert not re.search(r'permission[A-Z]|"decision"', gate)
    cfg = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for event, groups in cfg["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                assert h["command"] == f"odd-claude hook {event}"


def test_pre_tool_use_silent_with_rdd_off_with_rdd_on_a_delivery_gets_only_one_additional_context_notice_when_unreviewed(tmp_path):
    d, repo = delivery_repo(tmp_path)
    data = d / "data"

    def pre(command, tool="Bash"):
        r = hook("PreToolUse", {"session_id": "s1", "cwd": str(repo), "tool_name": tool, "tool_input": {"command": command}}, data)
        return r.exit_code, r.stdout

    def mode(verb):
        set_review_mode(verb, "global", str(repo), ModeOptions(data_dir=str(data)))

    silent = (0, "")
    mode("disable")  # explicit: the test must not depend on the RDD default
    for c in ("gh pr create --fill", "ls"):
        assert pre(c) == silent, c
    mode("disable")
    assert pre("git pushx") == silent
    mode("enable")
    for c in ("ls", "git status", "echo hi", "git pushx", "gh pr view 1"):
        assert pre(c) == silent, c
    assert pre("git push", "Read") == silent
    for c in ("gh pr create --fill", "gh pr merge 1"):
        code, stdout = pre(c)
        assert code == 0, c
        out = json.loads(stdout)
        assert list(out) == ["hookSpecificOutput"], c
        assert sorted(out["hookSpecificOutput"]) == ["additionalContext", "hookEventName"], c
        assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        assert isinstance(out["hookSpecificOutput"]["additionalContext"], str)
        assert not re.search(r'permission|"continue"|stopReason|"decision"', stdout, re.I), c
    # `git push` is a confirm-class command (S6b): the guard asks, and the delivery notice rides along as context.
    code, stdout = pre("git push origin feature")
    out = json.loads(stdout)["hookSpecificOutput"]
    assert code == 0 and out["permissionDecision"] == "ask" and "unreviewed candidate" in out["additionalContext"]
    mode("disable")
    out = json.loads(pre("git push origin feature")[1])["hookSpecificOutput"]
    assert out["permissionDecision"] == "ask" and "additionalContext" not in out
