"""Port of v9 cli/tasks.spec.ts (6 `test(` calls): the feature-document lint and the `tasks` CLI over real temp git repos."""
import json
import re
import subprocess

import pytest
from odd_claude.cli.tasks import tasks_cli
from odd_claude.lib.feature_doc import TASKS_LINT_SCHEMA, lint_feature_docs, render_tasks_lint


def git(cwd, *a):
    r = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *a], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def doc(branch, tasks, log="- L1: request\n- L2: T1 evidence"):
    return f"# Feature\nGoal. Branch: `{branch}`.\n\n## Specs\n\n- **S1** one\n\n## Tasks\n\n{tasks}\n\n## Log\n\n{log}\n"


OPEN = "- T1 | S1 | worker | pending — x; done when: spec passes"


def fixture(tmp_path, docs: dict):
    """A temp git repo on `main` with one commit; `feat/live` has its own commit, `feat/merged` is merged into main, `feat/fresh` sits at main's tip."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "odd" / "tasks").mkdir(parents=True)
    (root / "f.txt").write_text("0")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    git(root, "checkout", "-q", "-b", "feat/live")
    (root / "f.txt").write_text("1")
    git(root, "commit", "-q", "-am", "live")
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-q", "-b", "feat/merged")
    (root / "f.txt").write_text("2")
    git(root, "commit", "-q", "-am", "merged")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "merge", "feat/merged")
    git(root, "branch", "feat/fresh")
    for n, t in docs.items():
        (root / "odd" / "tasks" / n).write_text(t)
    return str(root)


def test_a_healthy_document_on_a_live_branch_has_no_finding(tmp_path):
    root = fixture(tmp_path, {"ok.md": doc("feat/live", OPEN), "fresh.md": doc("feat/fresh", OPEN)})
    lint = lint_feature_docs(root)
    assert lint.findings == []
    assert lint.files == 2
    assert render_tasks_lint(lint) == "Feature documents: 2, findings: 0"


def test_open_tasks_on_a_branch_that_is_merged_or_gone_are_reported_with_file_line_and_a_fix(tmp_path):
    root = fixture(tmp_path, {"gone.md": doc("feat/gone", OPEN), "merged.md": doc("feat/merged", OPEN)})
    lint = lint_feature_docs(root)
    assert [(x.file, x.line, x.rule) for x in lint.findings] == [("odd/tasks/gone.md", 2, "open-tasks-on-closed-branch"), ("odd/tasks/merged.md", 2, "open-tasks-on-closed-branch")]
    assert re.search(r"no longer exists locally.*mark finished tasks done", lint.findings[0].message)
    assert "already merged into main" in lint.findings[1].message


def test_a_closed_branch_with_every_task_done_is_not_reported(tmp_path):
    root = fixture(tmp_path, {"d.md": doc("feat/gone", "- T1 | S1 | worker | done — x")})
    assert lint_feature_docs(root).findings == []


def test_the_default_branch_comes_from_origin_head_when_set(tmp_path):
    root = fixture(tmp_path, {"m.md": doc("feat/merged", OPEN)})
    git(root, "branch", "trunk", "main")
    git(root, "update-ref", "refs/remotes/origin/trunk", "main")
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    git(root, "branch", "-m", "main", "other")
    assert "already merged into trunk" in lint_feature_docs(root).findings[0].message


def test_done_without_a_log_entry_open_without_done_when_and_missing_sections(tmp_path):
    tasks = "\n".join(["- T1 | S1 | worker | done — shipped", "- T2 | S1 | worker | pending — no check"])
    root = fixture(tmp_path, {"a.md": doc("feat/live", tasks, "- L1: T2 only"), "b.md": "# Bare\nBranch: `feat/live`.\n"})
    lint = lint_feature_docs(root)
    by = lambda f: [(x.line, x.rule) for x in lint.findings if x.file.endswith(f)]  # noqa: E731
    assert by("a.md") == [(10, "done-without-log"), (11, "open-without-done-when")]
    assert by("b.md") == [(1, "missing-section")] * 3
    msgs = "\n".join(x.message for x in lint.findings)
    assert "T1 is marked done but never appears in ## Log; append a Log entry" in msgs
    assert "no `done when: <observable check>`; append" in msgs
    assert 'no "## Specs" section; add it' in msgs


def test_the_cli_prints_text_json_with_the_schema_honors_cwd_exits_0_and_never_throws(tmp_path):
    root = fixture(tmp_path, {"gone.md": doc("feat/gone", OPEN)})
    t = tasks_cli(["--cwd", root])
    assert t.exit_code == 0
    assert re.match(r"^Feature documents: 1, findings: 1\nodd/tasks/gone\.md:2 open-tasks-on-closed-branch: ", t.stdout)
    j = json.loads(tasks_cli(["--json", "--cwd", root]).stdout)
    assert j["schema"] == TASKS_LINT_SCHEMA == "odd-claude.tasks-lint/v1"
    assert j["files"] == 1
    assert sorted(j["findings"][0]) == ["file", "line", "message", "rule"]
    none = tasks_cli(["--json"], lambda cmd, args: None)
    assert none.exit_code == 0
    assert json.loads(none.stdout)["note"] == "No odd/tasks directory in a git repository; nothing to lint."
    def boom(cmd, args):
        raise RuntimeError("x")

    assert tasks_cli([], boom).exit_code == 0


def test_the_cli_text_note_when_there_is_no_repository(tmp_path):
    r = tasks_cli(["--cwd", str(tmp_path)], lambda cmd, args: None)
    assert (r.exit_code, r.stdout) == (0, "No odd/tasks directory in a git repository; nothing to lint.")
