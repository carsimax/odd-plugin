"""Order of the combined `additionalContext`: PreToolUse (RDD delivery notice, then the writer advisory) and UserPromptSubmit (prompt anchor, then quota advice)."""
import json

from hooks.hookkit import git, hook
from hooks.stopkit import PKG_DEP, Fx


def context(r) -> str:
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]


def test_pre_tool_use_puts_the_delivery_notice_before_the_writer_advisory(tmp_path):
    (tmp_path / "work").mkdir()
    f = Fx(tmp_path / "work", "none", data=tmp_path / "data")
    f.with_origin()
    git(f.repo, "checkout", "-q", "-b", "feature")
    (f.repo / "package.json").write_text(PKG_DEP)
    git(f.repo, "commit", "-q", "-am", "deps")
    f.on()
    payload = {"session_id": "s1", "cwd": str(f.repo), "tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}, "agent_id": "a"}
    parts = context(hook("PreToolUse", payload, tmp_path / "data")).split("\n\n")
    assert [p.split(":")[0] for p in parts] == ["RDD", "Writers never commit, push or open or merge pull requests"]


def test_user_prompt_submit_puts_the_anchor_before_the_quota_advice(tmp_path):
    hook("StopFailure", {"session_id": "s1", "error": "rate_limit"}, tmp_path)
    parts = context(hook("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"}, tmp_path)).split("\n\n")
    assert parts[0].startswith("Reply-language anchor:") and parts[1].startswith("odd-claude quota recovery (advisory):") and len(parts) == 2
