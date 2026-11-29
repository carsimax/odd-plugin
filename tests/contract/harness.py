"""Test-only harness of the conformance layer:
 - real temp git worlds (a bare origin plus a clone on a feature branch) and plugin-data dirs, removed in teardown;
 - a FAKE `claude` reviewer executable (never the real binary) that answers from the prompt's own echo line;
 - a stdio MCP client that spawns the REAL server entry (resolved by impl.py) with that fake first on PATH.
Every spawned process gets a scrubbed environment (no GIT_*, no inherited secrets beyond PATH)."""
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from .impl import entry, run

CLEAN_ENV: dict[str, str] = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
CLEAN_ENV["GIT_CONFIG_NOSYSTEM"] = "1"


def git(cwd: str, *args: str) -> str:
    r = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "commit.gpgsign=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-C", cwd, *args],
        env=CLEAN_ENV, capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout


def write(path: str, text: str) -> None:
    Path(path).write_text(text)


# ---- worlds ----


@dataclass
class World:
    dir: str
    data: str
    origin: str
    repo: str
    common_dir: str

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def make_world() -> World:
    """A bare origin and a clone on branch `feature` (base `origin/main`): committed ranges are real deliveries."""
    d = os.path.realpath(tempfile.mkdtemp(prefix="odd-conf-"))
    origin, repo, data = os.path.join(d, "origin.git"), os.path.join(d, "repo"), os.path.join(d, "data")
    os.mkdir(repo)
    os.mkdir(data)
    git(repo, "init", "-q", "-b", "main")
    # Persisted in the repo config so copies (and the servers run on them) never spawn a detached auto-gc/maintenance that could prune objects mid-copy.
    git(repo, "config", "gc.auto", "0")
    git(repo, "config", "maintenance.auto", "false")
    write(os.path.join(repo, "package.json"), '{"name":"x"}\n')
    write(os.path.join(repo, "README.md"), "# t\n")
    write(os.path.join(repo, "a.txt"), "one\ntwo\nthree\n")
    write(os.path.join(repo, "b.txt"), "bee\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(d, "init", "-q", "--bare", "-b", "main", origin)
    git(origin, "config", "gc.auto", "0")
    git(origin, "config", "maintenance.auto", "false")
    git(repo, "remote", "add", "origin", origin)
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    git(repo, "checkout", "-q", "-b", "feature")
    return World(d, data, origin, repo, os.path.realpath(os.path.join(repo, ".git")))


def commit_high(w: World, v: str = "1.0.0") -> None:
    """The three tiers of the REAL classifier: dependency change = high, documentation = low, a deletion = medium."""
    write(os.path.join(w.repo, "package.json"), f'{{"name":"x","dependencies":{{"left-pad":"{v}"}}}}\n')
    git(w.repo, "commit", "-q", "-am", f"deps {v}")


def commit_low(w: World) -> None:
    write(os.path.join(w.repo, "README.md"), "# t\n\nmore docs\n")
    git(w.repo, "commit", "-q", "-am", "docs")


def commit_medium(w: World) -> None:
    git(w.repo, "rm", "-q", "b.txt")
    git(w.repo, "commit", "-q", "-m", "drop b")


# The target every delivery-bound scenario reviews: the committed range against the pushed base.
RANGE = {"target": "base-diff", "base_ref": "origin/main", "committed_only": True}


def copy_world(w: World) -> World:
    """A byte copy of a world in a new temp dir (the clone keeps pointing at the original bare origin, which must outlive it)."""
    d = os.path.realpath(tempfile.mkdtemp(prefix="odd-conf-"))
    shutil.copytree(w.dir, d, symlinks=True, dirs_exist_ok=True)
    return World(d, os.path.join(d, "data"), os.path.join(d, "origin.git"), os.path.join(d, "repo"), os.path.join(d, "repo", ".git"))


# ---- the fake reviewer ----

SEVERE = {
    "location": "a.txt:1",
    "severity": "CRITICAL",
    "claim": "a.txt breaks on empty input",
    "proof_refs": ["a.txt:1 reads the first line unchecked"],
    "evidence_class": "deterministic",
    "causal_disposition": "introduced",
}

_FAKE_SCRIPT = r'''#!__PYTHON__
import json, os, re, sys, time
cfg = json.loads(__CFG__)
prompt = sys.stdin.buffer.read().decode("utf-8")
def section(name):
    m = re.search(r"<<<ODD-DATA-\w+ " + name + r">>>\n([\s\S]*?)\n<<<END-ODD-DATA-\w+ " + name + r">>>", prompt)
    if not m:
        raise Exception("no " + name + " section")
    return m.group(1)
head = re.search(r"Role: (\w+)(?:, lens: (\w+))?\.", prompt)
role, lens = head.group(1), head.group(2)
with open(cfg["log"], "a") as f:
    f.write(json.dumps({"role": role, "lens": lens, "args": sys.argv[1:], "pid": os.getpid()}) + "\n")
echo = json.loads(re.search(r"Echo these fields verbatim in the result: (\{.*\})", prompt).group(1))
if role == "lens":
    result = {**echo, "inspection": {"status": "completed", "paths": section("changed-path-manifest").split("\n")}, "findings": cfg["findings"].get(lens) or [], "evidence": ["reviewed the complete candidate scope"]}
elif role == "refuter":
    ids = [x["id"] for x in json.loads(section("findings"))]
    result = {**echo, "results": [{"finding_id": i, "outcome": "corroborated", "proof_refs": ["a.txt:1 still fails"]} for i in ids]}
else:
    result = {**echo, "original_criteria": {"passed": True, "evidence": ["a.txt:1 now guards the empty input"]}, "correction_regression": {"passed": True, "evidence": ["the regression test passes"]}, "follow_ups": []}
out = "```json\n" + json.dumps(result) + "\n```\n"
if cfg["sleepMs"]:
    time.sleep(cfg["sleepMs"] / 1000)
sys.stdout.write(out)
'''


@dataclass
class FakeReviewer:
    dir: str
    bin_dir: str  # directory to put FIRST on the server's PATH
    log: str

    def calls(self) -> list[dict[str, Any]]:
        """One entry per `claude` invocation: the role and lens parsed from its prompt."""
        if not os.path.exists(self.log):
            return []
        return [json.loads(line) for line in Path(self.log).read_text().split("\n") if line != ""]

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def make_fake_reviewer(findings: dict[str, list[Any]] | None = None, sleep_ms: int = 0) -> FakeReviewer:
    """Writes `<dir>/bin/claude`, a script that answers like a well-behaved isolated reviewer: it echoes the identity fields the prompt asks
    for and reports `findings[lens]` (default none); refuters corroborate, validators pass. Each call appends a line to `<dir>/calls.jsonl`."""
    d = tempfile.mkdtemp(prefix="odd-conf-claude-")
    os.mkdir(os.path.join(d, "bin"))
    log = os.path.join(d, "calls.jsonl")
    cfg = json.dumps({"findings": findings or {}, "sleepMs": sleep_ms, "log": log})
    script = _FAKE_SCRIPT.replace("__PYTHON__", sys.executable).replace("__CFG__", repr(cfg))
    binary = os.path.join(d, "bin", "claude")
    Path(binary).write_text(script)
    os.chmod(binary, 0o755)
    return FakeReviewer(d, os.path.join(d, "bin"), log)


# ---- stdio MCP client ----


@dataclass
class Called:
    is_error: bool
    body: Any


class ServerDied(Exception):
    pass


class McpClient:
    def __init__(self, fake: FakeReviewer, world: World, env: dict[str, str] | None = None, preload: bool = False):
        full_env = {
            "PATH": os.pathsep.join([fake.bin_dir, os.environ.get("PATH", "")]),
            "HOME": world.dir,
            "CLAUDE_PLUGIN_DATA": world.data,
            "GIT_CONFIG_NOSYSTEM": "1",
            **(env or {}),
        }
        command, args = entry("review-server", preload=preload)
        self.proc = subprocess.Popen([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=full_env, cwd=world.repo)
        self.stderr = ""
        self._next_id = 0
        self._msgs: dict[int, Any] = {}
        self._eof = False
        self._cond = threading.Condition()
        self._threads = [threading.Thread(target=self._read_out, daemon=True), threading.Thread(target=self._read_err, daemon=True)]
        for t in self._threads:
            t.start()
        # Called with every tool result `call` returns (the lifecycle tests plug the envelope conformance check in here).
        self.observe: Callable[[str, Called], None] | None = None

    def _read_out(self) -> None:
        for raw in self.proc.stdout:  # type: ignore[union-attr]
            line = raw.decode("utf-8").rstrip("\n")
            if line == "":
                continue
            m = json.loads(line)
            with self._cond:
                self._msgs[m.get("id")] = m
                self._cond.notify_all()
        with self._cond:
            self._eof = True
            self._cond.notify_all()

    def _read_err(self) -> None:
        for raw in self.proc.stderr:  # type: ignore[union-attr]
            self.stderr += raw.decode("utf-8", "replace")

    def _send(self, obj: Any) -> None:
        try:
            self.proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]
        except (BrokenPipeError, ValueError, OSError):
            pass  # a dead server: the wait below reports it

    def rpc(self, method: str, params: Any, timeout: float = 180) -> Any:
        self._next_id += 1
        rid = self._next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        with self._cond:
            while rid not in self._msgs:
                if self._eof:
                    raise ServerDied(method)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"{method}: no answer in {timeout}s")
                self._cond.wait(min(left, 1.0))
            return self._msgs.pop(rid)

    def initialize(self) -> None:
        r = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "odd-conformance", "version": "1"}})
        assert "error" not in r, r
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, name: str, args: dict[str, Any] | None = None) -> Called:
        res = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        assert "error" not in res, json.dumps(res.get("error"))
        result = res["result"]
        assert len(result["content"]) == 1
        called = Called(result.get("isError") is True, json.loads(result["content"][0]["text"]))
        if self.observe is not None:
            self.observe(name, called)
        return called

    def call_or_die(self, name: str, args: dict[str, Any] | None = None) -> "Called | str":
        """Like `call`, but returns `"died"` when the server process exits before it answered (kill -9 injection)."""
        try:
            res = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        except ServerDied:
            return "died"
        result = res["result"]
        return Called(result.get("isError") is True, json.loads(result["content"][0]["text"]))

    def exit_info(self) -> tuple[int | None, str | None]:
        """Waits for the process to exit and returns its (code, signal name)."""
        rc = self.proc.wait()
        return (None, signal.Signals(-rc).name) if rc < 0 else (rc, None)

    def close(self) -> int:
        """Ends stdin and waits for the server to exit (0 expected)."""
        try:
            self.proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        rc = self.proc.wait()
        for t in self._threads:
            t.join(timeout=10)
        return rc

    def kill(self) -> None:
        self.proc.kill()
        self.proc.wait()


@contextmanager
def with_client(fake: FakeReviewer, world: World, env: dict[str, str] | None = None, preload: bool = False) -> Iterator[McpClient]:
    c = McpClient(fake, world, env, preload)
    ok = False
    try:
        c.initialize()
        yield c
        ok = True
    finally:
        code = c.close()
        if ok:
            assert code == 0, f"server exit code (stderr: {c.stderr})"
            assert c.stderr == "", "the server writes nothing to stderr"


def good(c: Called) -> Any:
    assert c.is_error is False, json.dumps(c.body)[:600]
    return c.body


def error_code(c: Called) -> str:
    assert c.is_error is True, json.dumps(c.body)[:600]
    return c.body["error"]["code"]


# ---- consent invocation -> tool arguments ----


def parse_invocation(invocation: str) -> tuple[str, dict[str, str]]:
    """A consent choice's invocation as the tool call it names: `review_x --a-b v` becomes {a_b: "v"}."""
    tokens: list[str] = []
    cur = ""
    quoted = False
    anyq = False
    i = 0
    while i < len(invocation):
        ch = invocation[i]
        if quoted:
            if ch == "'":
                quoted = False
            else:
                cur += ch
        elif ch == "'":
            quoted = True
            anyq = True
        elif ch == "\\" and i + 1 < len(invocation):
            i += 1
            cur += invocation[i]
        elif ch == " ":
            if cur != "" or anyq:
                tokens.append(cur)
            cur = ""
            anyq = False
        else:
            cur += ch
        i += 1
    if cur != "" or anyq:
        tokens.append(cur)
    return tokens[0], {tokens[i][2:].replace("-", "_"): tokens[i + 1] for i in range(1, len(tokens), 2)}


def consent_args(envelope: Any, answer: str) -> dict[str, str]:
    choice = next((x for x in envelope["choices"] if x["answer"] == answer), None)
    assert choice, f"a {answer} choice"
    tool, args = parse_invocation(choice["invocation"])
    assert tool == "review_answer_consent"
    return args


def lit(args: list[dict[str, str]]) -> dict[str, str]:
    """Literal arguments of a status transition: names snake_cased, values as given."""
    return {a["name"].replace("-", "_"): a["value"] for a in args}


# ---- store inspection (read-only) ----


def lineage_dirs(common_dir: str) -> list[str]:
    root = os.path.join(common_dir, "odd-plugin", "review-transactions", "v2")
    return sorted(n for n in os.listdir(root) if re.match(r"^review-[0-9a-f]{16}$", n)) if os.path.exists(root) else []


def store_files(common_dir: str) -> list[str]:
    """Every file under <commonDir>/odd-plugin, relative, sorted (temp-file / orphan checks)."""
    base = os.path.join(common_dir, "odd-plugin")
    out: list[str] = []

    def walk(rel: str) -> None:
        for e in os.scandir(os.path.join(base, rel)):
            r = e.name if rel == "" else f"{rel}/{e.name}"
            if e.is_dir(follow_symlinks=False):
                walk(r)
            else:
                out.append(r)

    if os.path.exists(base):
        walk("")
    return sorted(out)


# ---- the entry commands a client drives besides the server (RDD mode switch, delivery hook, Stop hook) ----


def set_review_mode(verb: str, w: Any) -> None:
    """The RDD mode switch through its CLI entry, scoped to the world's data dir."""
    r = run("review-mode", [verb, "--scope", "global", "--cwd", w.repo, "--data-dir", w.data], env={"PATH": os.environ.get("PATH", ""), "HOME": w.dir})
    assert r.returncode == 0, f"review-mode {verb}: {r.stderr}"


def run_hook(event: str, inp: dict[str, Any], w: Any) -> tuple[int, str]:
    """A hook event as Claude Code invokes it: the hook entry with the JSON on stdin; (exit code, stdout without the entry's trailing newline)."""
    r = run("hook-runner", [event], input=json.dumps(inp), env={"PATH": os.environ.get("PATH", ""), "HOME": w.dir, "ODD_CLAUDE_DATA": w.data, "GIT_CONFIG_NOSYSTEM": "1"})
    return r.returncode, re.sub(r"\n$", "", r.stdout)


# ---- frozen contract strings clients rely on ----

# The tools the review server registers (tools/list order).
REVIEW_TOOL_NAMES = [
    "review_assess", "review_inspect", "review_start", "review_status", "review_answer_consent",
    "review_capture", "review_capture_group", "review_acknowledge_approved", "review_complete", "review_session_permission", "review_run",
]

# The one advisory notice of the delivery hook for an unreviewed candidate.
UNREVIEWED_DELIVERY_NOTICE = "RDD: this repository has an unreviewed candidate; review it before delivery."
