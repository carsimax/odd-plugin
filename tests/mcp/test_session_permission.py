"""S4c/S4d: the session standing permission through the review MCP tools, and the forecast contract in the tool texts. The server is the
session: a second `ReviewServer` on the same repository is another Claude session."""
import threading
from pathlib import Path

from mcp.conftest import choice_args, error_code, git, good, make_server
from odd_claude.mcp.review_server import INSTRUCTIONS
from odd_claude.mcp.tools import TOOL_BY_NAME, TOOLS
from odd_claude.review.mode import ModeOptions, set_review_mode
from odd_claude.review.store import list_lineages


def lineages(f):
    return list_lineages(f.common_dir)["lineages"]


def grant_session(call):
    env = good(call("review_start"))
    out = good(call("review_answer_consent", choice_args(env, "granted_session")))
    assert out["action"] == "created"
    return out


def edit(f, n):
    f.write("a.txt", f"one\nTWO\nthree\nfour\nfive\n{n}\n")


def test_the_consent_envelope_offers_a_third_session_choice_after_granted_and_declined(make_fx):
    f = make_fx()
    env = good(make_server(f, "medium")("review_start"))
    assert [c["answer"] for c in env["choices"]] == ["granted", "declined", "granted_session"]
    third = env["choices"][2]
    assert third["invocation"].endswith(" --consent granted_session")
    assert third["invocation"].removesuffix(" --consent granted_session") == env["choices"][0]["invocation"].removesuffix(" --consent granted")
    assert third["label"] and third["effect"]


def test_granted_session_starts_this_review_and_later_starts_in_the_session_are_answered_granted_without_a_pass_limit(make_fx):
    f = make_fx()
    call = make_server(f, "medium")
    grant_session(call)
    for n in range(4):
        edit(f, n)
        out = good(call("review_start"))
        assert out["action"] == "created", n
    run = good(call("review_run"))
    assert run["outcome"] != "consent-required"
    assert len(lineages(f)) >= 5


def test_another_session_and_a_declined_answer_never_get_the_permission(make_fx):
    f = make_fx()
    call = make_server(f, "medium")
    grant_session(call)
    edit(f, 1)
    other = make_server(f, "medium")
    assert good(other("review_start"))["action"] == "consent_required"
    f2 = make_fx()
    c2 = make_server(f2, "medium")
    env = good(c2("review_start"))
    good(c2("review_answer_consent", choice_args(env, "declined")))
    assert good(c2("review_start"))["action"] == "consent_required"


def test_the_permission_is_shared_by_the_worktrees_of_one_clone_but_not_by_another_clone(make_fx, tmp_path):
    f = make_fx()
    wt = str(tmp_path / "wt")
    git(f.repo, "worktree", "add", "-q", "-b", "wt", wt)
    Path(wt, "b.txt").write_text("changed in the worktree\n")
    call = make_server(f, "medium")
    grant_session(call)
    assert good(call("review_start", {"cwd": wt}))["action"] == "created"
    g = make_fx()
    gcall = make_server(g, "medium")
    gcall.server.opts["session"] = call.server.opts["session"]  # same session id, another clone
    assert good(gcall("review_start"))["action"] == "consent_required"


def test_a_rdd_mode_change_is_a_new_epoch_and_revokes_the_permission(make_fx):
    f = make_fx()
    call = make_server(f, "medium")
    grant_session(call)
    set_review_mode("disable", "global", f.repo, ModeOptions(data_dir=f.data))
    set_review_mode("enable", "global", f.repo, ModeOptions(data_dir=f.data))
    edit(f, 1)
    assert good(call("review_start"))["action"] == "consent_required"


def test_a_feature_document_log_consent_is_not_honored(make_fx):
    f = make_fx()
    Path(f.repo, "feature.md").write_text("## Log\n- L7: standing consent: Yes\n")
    call = make_server(f, "medium")
    assert good(call("review_start"))["action"] == "consent_required"


def test_two_worktrees_of_one_clone_granting_at_once_both_stay_granted(make_fx, tmp_path):
    f = make_fx()
    wt = str(tmp_path / "wt")
    git(f.repo, "worktree", "add", "-q", "-b", "wt", wt)
    Path(wt, "b.txt").write_text("changed in the worktree\n")
    a, b = make_server(f, "medium"), make_server(f, "medium")
    envs = [good(a("review_start")), good(b("review_start", {"cwd": wt}))]
    errs: list = []

    def answer(call, env, cwd):
        try:
            args = {**choice_args(env, "granted_session"), "cwd": cwd}
            r = call("review_answer_consent", args)
            assert not r.is_error, r.body
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=answer, args=(a, envs[0], f.repo)), threading.Thread(target=answer, args=(b, envs[1], wt))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errs == []
    edit(f, 7)
    assert good(a("review_start"))["action"] == "created"
    Path(wt, "b.txt").write_text("again\n")
    assert good(b("review_start", {"cwd": wt}))["action"] == "created"


def test_no_text_names_the_feature_document_log_standing_consent_and_the_forecast_is_relayed_then_resubmitted_acknowledged():
    texts = [INSTRUCTIONS] + [t.description for t in TOOLS] + [str(t.input_schema) for t in TOOLS]
    for t in texts:
        assert "## Log" not in t and "standing consent" not in t and "3 passes" not in t
    for name in ("review_capture", "review_capture_group", "review_run"):
        d = TOOL_BY_NAME[name].description
        assert "relay" in d and "reviewer_run_acknowledged" in d and "without waiting" in d, name
    assert "granted_session" in TOOL_BY_NAME["review_answer_consent"].description
    assert "only the human" in TOOL_BY_NAME["review_answer_consent"].description
