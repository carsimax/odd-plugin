"""Every persisted format has a frozen fixture under test-fixtures/contracts/<format>/ (see docs/contracts/persisted-formats.md). Each JSON
fixture is fed to the implementation through an entry command and must be read without a schema error; Scratch, Logs, Agent status,
Output schemas and Data dir env are checked against a fresh run in a sandbox. Nothing here imports a product module."""
import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .harness import git, make_fake_reviewer, make_world, RANGE, with_client
from .impl import REPO_ROOT, run
from .store import read_state, store_root_for, validate_receipt

FIX = REPO_ROOT / "test-fixtures" / "contracts"
FORMATS = ["session-state", "plugin-state", "agent-status", "scratch", "logs", "output-schemas", "review-store", "installer", "data-dir-env"]
SID = "sess-contract-0001"
STAMP = "2026-11-19T10:00:00.000Z"


def fx(fmt: str, name: str) -> str:
    return (FIX / fmt / name).read_text()


def fill(text: str, sandbox: str) -> str:
    """A fixture as planted: placeholders replaced by sandbox values."""
    return text.replace("<SANDBOX>", sandbox).replace("<TIMESTAMP>", STAMP)


def norm(text: str, sandbox: str) -> str:
    """Fresh output as captured: sandbox path and timestamps replaced by placeholders (the capture normalization)."""
    return re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", "<TIMESTAMP>", text.replace(sandbox, "<SANDBOX>"))


class Box:
    def __init__(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="odd-fixtures-"))
        self.home = os.path.join(self.root, "home")
        self.data = os.path.join(self.root, "data")
        self.work = os.path.join(self.root, "work")
        for d in (self.home, self.data, self.work):
            os.mkdir(d)

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"PATH": os.environ.get("PATH", ""), "HOME": self.home, "GIT_CONFIG_NOSYSTEM": "1", **(extra or {})}


@contextmanager
def sandboxed():
    b = Box()
    try:
        yield b
    finally:
        shutil.rmtree(b.root, ignore_errors=True)


def plant(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Path(path).write_text(text)


def hook(b: Box, event: str, inp: str):
    return run("hook-runner", [event], input=inp, env=b.env({"ODD_CLAUDE_DATA": b.data}))


def test_nine_persisted_formats_each_have_a_fixture_directory():
    """the 9 persisted formats each have a fixture directory with a captured file"""
    assert sorted(n for n in os.listdir(FIX) if (FIX / n).is_dir()) == sorted(FORMATS)
    for f in FORMATS:
        assert len(os.listdir(FIX / f)) > 0, f"{f} has no captured file"


def test_session_state_read_back_by_status_cli():
    """Session state: the captured envelope is read back by the status CLI"""
    with sandboxed() as b:
        doc = json.loads(fx("session-state", "session.json"))
        assert doc["version"] == 1
        plant(os.path.join(b.data, "sessions", f"{SID}.json"), fill(fx("session-state", "session.json"), b.root))
        r = run("status", ["--json", "--session", SID], env=b.env({"ODD_CLAUDE_DATA": b.data}))
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["session"]["state"] == json.loads(fill(json.dumps(doc["data"]), b.root))
        # control: another schema version is ignored, so the assertion above really proves a read
        plant(os.path.join(b.data, "sessions", f"{SID}.json"), json.dumps({**doc, "version": 2}))
        assert json.loads(run("status", ["--json", "--session", SID], env=b.env({"ODD_CLAUDE_DATA": b.data})).stdout)["session"]["state"] == {}


def test_plugin_wide_state_read_back_by_their_clis():
    """Plugin-wide state: delegation.json and review-mode.json are read back by their CLIs"""
    with sandboxed() as b:
        for f in os.listdir(FIX / "plugin-state"):
            plant(os.path.join(b.data, f), fx("plugin-state", f))
        c = run("coordinator", [], env=b.env({"ODD_CLAUDE_DATA": b.data}))
        assert c.returncode == 0, c.stderr
        assert re.search(r"^coordinator mode: on \(stored\)", c.stdout)
        m = run("review-mode", ["status", "--json", "--cwd", b.work], env=b.env({"ODD_CLAUDE_DATA": b.data}))
        assert m.returncode == 0, m.stderr
        assert json.loads(m.stdout)["status"] == {"global": "on", "cloneLocal": "n/a", "problems": [], "effective": "on", "source": "global"}


def test_agent_status_scratch_and_logs_fresh_run_reproduces_fixtures():
    """Agent status, Scratch and Logs: a fresh sandbox run reproduces the fixtures"""
    with sandboxed() as b:
        assert hook(b, "SessionStart", json.dumps({"session_id": SID, "cwd": b.work, "source": "startup"})).returncode == 0
        assert hook(b, "UserPromptSubmit", json.dumps({"session_id": SID, "cwd": b.work, "prompt": "hello"})).returncode == 0
        status_file = os.path.join(b.data, "status", f"{SID}.json")
        fresh = norm(Path(status_file).read_text(), b.root)
        assert fresh == fx("agent-status", "agent-status.json")
        assert json.loads(fresh)["schema"] == "odd-claude.agent-status/v1"
        assert os.stat(status_file).st_mode & 0o777 == 0o600

        def mode(p: str) -> str:
            return format(os.stat(p).st_mode & 0o777, "o").rjust(4, "0")

        listing = "\n".join([f"{mode(os.path.join(b.data, 'scratch'))} d scratch/", f"{mode(os.path.join(b.data, 'scratch', SID))} d scratch/{SID}/", ""])
        assert listing == fx("scratch", "listing.txt")
        bad = hook(b, "SessionStart", "null")
        assert bad.returncode == 0
        assert bad.stdout == ""
        assert norm(Path(b.data, "logs", "hooks.log").read_text(), b.root) == fx("logs", "hooks.log")


def test_output_schemas_reproduce_fixtures():
    """Output schemas: stats, retro and tasks-lint outputs reproduce the fixtures"""
    with sandboxed() as b:
        transcript = os.path.join(b.root, "transcript.jsonl")
        shutil.copyfile(FIX / "output-schemas" / "transcript.jsonl", transcript)
        hook(b, "UserPromptSubmit", json.dumps({"session_id": SID, "cwd": b.work, "prompt": "again", "transcript_path": transcript}))
        stats = run("stats", ["--json", "--session", SID, "--data-dir", b.data], env=b.env())
        assert norm(stats.stdout, b.root) == fx("output-schemas", "stats.json")
        retro = run("retro", ["--json", "--transcript", transcript], env=b.env())
        assert norm(retro.stdout, b.root) == fx("output-schemas", "retro.json")
        repo = os.path.join(b.root, "tasksrepo")
        os.makedirs(os.path.join(repo, "odd", "tasks"))
        git(repo, "init", "-q", "-b", "main")
        shutil.copyfile(FIX / "output-schemas" / "feature.md", os.path.join(repo, "odd", "tasks", "feature.md"))
        lint = run("tasks", ["--json", "--cwd", repo], env=b.env())
        assert norm(lint.stdout, b.root) == fx("output-schemas", "tasks-lint.json")
        for name, schema in [("stats.json", "odd-claude.stats/v1"), ("retro.json", "odd-claude.retro/v1"), ("tasks-lint.json", "odd-claude.tasks-lint/v1")]:
            assert json.loads(fx("output-schemas", name))["schema"] == schema


def test_review_store_captured_lineage_read_by_server_and_byte_identical():
    """Review store: the captured lineage is read by the review server without a store error and stays byte-identical"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        state = json.loads(fx("review-store", "review-state.json"))
        d = os.path.join(store_root_for(w.common_dir), state["lineage_id"])
        os.makedirs(d, mode=0o700)
        for f in ["review-state.json", "review-receipt.json"]:
            fd = os.open(os.path.join(d, f), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as out:
                out.write(fx("review-store", f))
        # the fixture verifies on its own: revision hash, receipt hash, state <-> receipt binding
        assert read_state(w.common_dir, state["lineage_id"])["state"] == "approved"
        ok, rest = validate_receipt(json.loads(fx("review-store", "review-receipt.json")))
        assert ok is True, json.dumps(rest)
        with with_client(fake, w) as c:
            r = c.call("review_status", dict(RANGE))
            assert r.is_error is False, json.dumps(r.body)[:400]
        for f in ["review-state.json", "review-receipt.json"]:
            assert Path(d, f).read_text() == fx("review-store", f)
    finally:
        w.cleanup()
        fake.cleanup()


def test_installer_captured_manifest_and_settings_state_read_by_uninstall_dry_run():
    """Installer: the captured manifest.json and settings-state.json are read by uninstall --dry-run; a wrong version is rejected"""
    with sandboxed() as b:
        odd = os.path.join(b.home, ".odd-claude")
        os.mkdir(os.path.join(b.home, ".claude"))
        for f in ["manifest.json", "settings-state.json"]:
            plant(os.path.join(odd, f), fill(fx("installer", f), b.root))
        ok = run("installer", ["uninstall", "--dry-run", "--json"], env=b.env())
        doc = json.loads(ok.stdout)
        assert ok.returncode == 0, ok.stderr
        assert doc["ok"] is True
        assert [s for s in doc["steps"] if s["status"] == "failed"] == []
        # control: the same command refuses a manifest of another version
        plant(os.path.join(odd, "manifest.json"), json.dumps({**json.loads(fx("installer", "manifest.json")), "version": 2}))
        bad = run("installer", ["uninstall", "--dry-run", "--json"], env=b.env())
        assert bad.returncode == 1
        assert json.loads(bad.stdout)["ok"] is False
        assert os.path.exists(os.path.join(odd, "manifest.json"))


def test_data_dir_env_every_row_resolves_to_its_data_dir():
    """Data dir env: every row of the table resolves to its data dir"""
    with sandboxed() as b:
        table = json.loads(fill(fx("data-dir-env", "table.json"), b.root))
        assert len(table) >= 7
        for row in table:
            r = run("status", ["--json"], env=b.env(row["env"]))
            assert r.returncode == 0, r.stderr
            assert json.loads(r.stdout)["dataDir"] == row["dataDir"], json.dumps(row["env"])
