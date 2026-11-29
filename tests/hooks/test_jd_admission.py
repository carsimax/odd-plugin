"""S5b: the Judgment Day fix-dispatch admission as a PreToolUse decision on the Agent tool (`subagent_type: odd-jd-fix`). Port of gentle-shell
tests/judgment-day-severity-admission.test.ts and tests/judgment-day-dispatch-diagnostics.test.ts (S1-S5). Host substitution: the generic
first line names `subagent_type: "odd-jd-fix"` where upstream names `agent: "jd-fix-agent"`; the tool input carries the dispatch in `prompt`."""
import json
from pathlib import Path

import pytest
from odd_claude.hooks.lazy import run_hook_lazy
from odd_claude.lib.judgment_day.policy import canonical_hash
from odd_claude.lib.state import StateOptions
from odd_claude.review.mode import ModeOptions, set_review_mode

from hooks.hookkit import SAFE_ENV, hook

GENERIC_PREFIX = 'Judgment Day fix dispatch requires exactly one `subagent_type: "odd-jd-fix"`,'
ROOT = Path(__file__).resolve().parents[2]


def row(id, severity="CRITICAL"):
    return {"id": id, "lens": "judgment-day", "location": "src/target.py:1", "severity": severity, "status_at_freeze": "open",
            "evidence_class": "deterministic", "evidence_claim": "Controlled concrete impact at the frozen location."}


def prompt(ids=None, rows=None, hash=None, row_lines=None, skip=None, surfaces=("src/target.py",)):
    rows = rows if rows is not None else [row("JD-A-001")]
    ids = ids if ids is not None else ["JD-A-001"]
    sections = [
        ["## Judgment Day activation", "User explicitly requested Judgment Day."],
        ["## Exact authorized severe IDs", *[f"- `{i}`" for i in ids]],
        ["## Judgment Day correction batch", "Round: 1 of 2.", f"Frozen ledger SHA-256: `{hash or canonical_hash(rows)}`"],
        ["## Exact frozen finding rows", *(row_lines if row_lines is not None else [json.dumps(r) for r in rows])],
        ["## Allowed edit surfaces", *surfaces],
    ]
    return "\n".join(line for s in sections if s[0] != skip for line in s)


@pytest.fixture
def env(tmp_path):
    return {"ODD_CLAUDE_HOME": str(tmp_path / "odd"), "HOME": str(tmp_path)}


def admit(tmp_path, env, text, tool="Agent", agent="odd-jd-fix", **extra):
    r = hook("PreToolUse", {"session_id": "s", "cwd": str(tmp_path / "proj"), "tool_name": tool,
                            "tool_input": {"description": "fix", "subagent_type": agent, "prompt": text, **extra}}, tmp_path, env=env)
    assert r.exit_code == 0
    if not r.stdout:
        return None
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"]


def test_severity_admission_pinpoints_unsupported_severity_without_promoting_it(tmp_path, env):
    for severity in ("BLOCKER", "CRITICAL"):
        assert admit(tmp_path, env, prompt(rows=[row("JD-A-001", severity)])) is None, severity
    for severity in ("HIGH", "MAJOR"):
        text = prompt(rows=[row("JD-A-001", severity)])
        before = text
        reason = admit(tmp_path, env, text)
        assert f'Unsupported Judgment Day severity "{severity}"' in reason
        assert "BLOCKER, CRITICAL, WARNING, SUGGESTION" in reason
        assert text == before
    for severity in ("WARNING", "SUGGESTION"):
        reason = admit(tmp_path, env, prompt(rows=[row("JD-A-001", severity)]))
        assert "informational" in reason and "not eligible" in reason
    wrong = prompt().replace(canonical_hash([row("JD-A-001")]), "0" * 64)
    assert admit(tmp_path, env, wrong) is not None, "valid severity never bypasses the frozen hash"


def test_s1_each_failed_clause_gets_its_own_line_after_the_unchanged_generic_first_line(tmp_path, env):
    reason = admit(tmp_path, env, prompt(skip="## Exact frozen finding rows"))
    lines = reason.split("\n")
    assert lines[0].startswith(GENERIC_PREFIX)
    assert "Dispatch sections are missing, duplicated, malformed or out of order; required exact headings in order: `## Judgment Day activation`, `## Exact authorized severe IDs`, `## Judgment Day correction batch`, `## Exact frozen finding rows`, `## Allowed edit surfaces`." in lines

    lines = admit(tmp_path, env, prompt(row_lines=["not json"])).split("\n")
    assert "Frozen finding row 1 is not canonical: it must be one JSON object per line with exactly the fields id, lens, location, severity, status_at_freeze, evidence_class, evidence_claim, lens `judgment-day`, severity BLOCKER or CRITICAL, status_at_freeze `open`, and non-empty text fields." in lines

    lines = admit(tmp_path, env, prompt(ids=["JD-A-001", "JD-A-002"])).split("\n")
    assert "Authorized IDs (JD-A-001, JD-A-002) must equal the BLOCKER/CRITICAL open frozen row IDs (JD-A-001) in the same order, one row per ID, no duplicates." in lines
    assert [line for line in lines if line.startswith("Frozen ledger SHA-256 mismatch")] == [], "no hash line when rows are not usable"


def test_s2_hash_mismatch_states_the_expected_digest_and_the_formula(tmp_path, env):
    reason = admit(tmp_path, env, prompt(hash="0" * 64))
    expected = canonical_hash([row("JD-A-001")])
    assert f"Frozen ledger SHA-256 mismatch: declared `{'0' * 64}`, expected `{expected}`. The digest is the lowercase SHA-256 of the canonical JSON (compact, sorted keys) of the parsed frozen rows ARRAY of this dispatch, not of the row text and not of the full ledger." in reason.split("\n")


def test_s3_an_id_outside_the_grammar_is_named_with_the_grammar_and_an_example(tmp_path, env):
    reason = admit(tmp_path, env, prompt(ids=["JD-001"], rows=[row("JD-001")]))
    assert "Invalid authorized ID(s) `JD-001`: IDs must match `JD-[A-Z][A-Z0-9]*-\\d+` (the lens-letter segment is mandatory), for example `JD-A-001`." in reason.split("\n")


def test_s4_skill_docs_state_the_hash_preimage_and_the_id_grammar():
    for rel in ("SKILL.md", "references/prompts-and-formats.md"):
        text = (ROOT / "payload" / "skills" / "judgment-day" / rel).read_text(encoding="utf-8")
        for phrase in ("`JD-[A-Z][A-Z0-9]*-\\d+`", "JSON array of the dispatched rows", "compact, sorted-keys", "covers the dispatched rows only", "Frozen ledger SHA-256"):
            assert phrase in text, f"{rel}: {phrase}"


def test_s5_strictness_unchanged_canonical_dispatch_admitted_non_canonical_still_rejected(tmp_path, env):
    assert admit(tmp_path, env, prompt()) is None
    assert admit(tmp_path, env, prompt(rows=[row("JD-A-001"), row("JD-B-002")], ids=["JD-A-001", "JD-B-002"])) is None
    for bad in (prompt(hash="0" * 64), prompt(ids=["JD-001"], rows=[row("JD-001")]), prompt(row_lines=["x"]), prompt(skip="## Allowed edit surfaces")):
        assert admit(tmp_path, env, bad) is not None


def test_the_allowed_edit_surfaces_section_must_hold_narrow_repository_relative_paths(tmp_path, env):
    for surfaces in ((), ("/etc",), ("~/x",), ("../x",), (".",), ("**/*.py",), ("src/../x",), ("`src/a b.py` trailing",)):
        assert admit(tmp_path, env, prompt(surfaces=surfaces)) is not None, surfaces
    for surfaces in (("src/target.py", "tests/"), ("- `src/my dir/a.py`",), ("src/**/*.py",), ("./src/a.py",)):
        assert admit(tmp_path, env, prompt(surfaces=surfaces)) is None, surfaces


def test_the_admission_only_applies_to_the_odd_jd_fix_launch_and_accepts_the_task_alias(tmp_path, env):
    bad = prompt(hash="0" * 64)
    assert admit(tmp_path, env, bad, tool="Task") is not None
    assert admit(tmp_path, env, bad, agent="odd-worker") is None
    assert admit(tmp_path, env, bad, agent="odd-jd-judge-a") is None
    assert admit(tmp_path, env, "", agent=None) is None
    r = hook("PreToolUse", {"session_id": "s", "cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": "echo hi", "prompt": bad, "subagent_type": "odd-jd-fix"}}, tmp_path, env=env)
    assert r.stdout == ""


def test_a_non_string_prompt_is_rejected_not_crashed(tmp_path, env):
    r = hook("PreToolUse", {"session_id": "s", "cwd": str(tmp_path), "tool_name": "Agent", "tool_input": {"subagent_type": "odd-jd-fix", "prompt": 5}}, tmp_path, env=env)
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_lazy_rdd_off_path_runs_the_admission_too(tmp_path):
    data, cwd = tmp_path / "data", tmp_path / "proj"
    cwd.mkdir()
    set_review_mode("disable", "global", str(cwd), ModeOptions(data_dir=str(data)))
    opts = StateOptions(data_dir=str(data), env=dict(SAFE_ENV))
    stdin = lambda text: json.dumps({"session_id": "s", "cwd": str(cwd), "tool_name": "Agent", "tool_input": {"subagent_type": "odd-jd-fix", "prompt": text}})  # noqa: E731
    denied = json.loads(run_hook_lazy("PreToolUse", stdin(prompt(hash="0" * 64)), opts).stdout)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny" and denied["permissionDecisionReason"].startswith(GENERIC_PREFIX)
    assert run_hook_lazy("PreToolUse", stdin(prompt()), opts).stdout == ""


def test_duplicate_ids_bad_batch_and_bad_activation_each_get_their_upstream_line(tmp_path, env):
    assert "Authorized IDs must be a non-empty list of unique IDs." in admit(tmp_path, env, prompt(ids=["JD-A-001", "JD-A-001"])).split("\n")
    lines = admit(tmp_path, env, prompt().replace("Round: 1 of 2.", "Round: 3 of 2.")).split("\n")
    assert "The `## Judgment Day correction batch` section must be exactly `Round: 1 of 2.` or `Round: 2 of 2.` followed by `Frozen ledger SHA-256: \\`<64 lowercase hex>\\``." in lines
    lines = admit(tmp_path, env, prompt().replace("User explicitly requested Judgment Day.", "Maybe.")).split("\n")
    assert "The `## Judgment Day activation` section must contain only `User explicitly requested Judgment Day.`." in lines


def test_a_whole_repository_surface_is_denied_with_the_generic_line_only(tmp_path, env):
    reason = admit(tmp_path, env, prompt(surfaces=(".",)))
    assert reason.startswith(GENERIC_PREFIX) and "\n" not in reason


def test_a_crlf_canonical_dispatch_is_admitted_like_upstream(tmp_path, env):
    assert admit(tmp_path, env, prompt().replace("\n", "\r\n")) is None
