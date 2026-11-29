"""The black-box half of the review server tests: the server entry (resolved by impl.py) run as a real process over stdio."""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .harness import REVIEW_TOOL_NAMES, git
from .impl import entry


def spawn_server() -> subprocess.Popen:
    command, args = entry("review-server")
    assert os.path.exists(args[0]), args[0]
    return subprocess.Popen([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": os.environ.get("PATH", ""), "HOME": tempfile.gettempdir()})


def test_server_speaks_mcp_over_stdio():
    """the compiled server speaks MCP over stdio: only protocol on stdout, nothing on stderr, exits when stdin closes"""
    child = spawn_server()
    out, err = child.communicate(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n'
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n',
        timeout=60,
    )
    assert child.returncode == 0
    assert err == b""
    msgs = [json.loads(line) for line in out.decode().strip().split("\n")]
    assert len(msgs) == 2
    assert msgs[0]["result"]["protocolVersion"] == "2025-06-18"
    assert [t["name"] for t in msgs[1]["result"]["tools"]] == REVIEW_TOOL_NAMES


def test_m2_large_reply_is_complete_when_stdin_closes_right_after_the_request():
    """m2: a large reply is complete when stdin closes right after the request"""
    d = os.path.realpath(tempfile.mkdtemp(prefix="odd-mcp-"))
    try:
        repo = os.path.join(d, "repo")
        os.mkdir(repo)
        git(repo, "init", "-q", "-b", "main")
        Path(repo, "a.txt").write_text("one\ntwo\nthree\n")
        Path(repo, "b.txt").write_text("bee\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
        Path(repo, "a.txt").write_text("one\nTWO\nthree\nfour\nfive\n")

        def long(c: str) -> str:
            return c * 200

        for i in range(200):
            sub = os.path.join(repo, f"d{i}{long('x')}", long("y"))
            os.makedirs(sub)
            Path(sub, f"{long('f')}.txt").write_text(f"{i}\n")
        git(repo, "add", "-A")
        child = spawn_server()
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "review_assess", "arguments": {"cwd": repo, "projection": "staged"}}}) + "\n"
        out, _ = child.communicate(request.encode(), timeout=120)
        assert child.returncode == 0
        text = out.decode("utf-8")
        assert len(text) > 65536 * 1.5, f"the reply is larger than one pipe buffer ({len(text)})"
        assert text.endswith("\n"), "the reply ends with a newline"
        msg = json.loads(text)
        assert msg["id"] == 1
        body = json.loads(msg["result"]["content"][0]["text"])
        assert body["outcome"] == "assessed"
        assert body["changed_paths_total"] == 201, "200 new files plus a.txt"
        assert len(body["changed_paths"]) == 200, "bounded"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_server_entry_exits_cleanly_on_sigterm():
    """the server entry exits cleanly on SIGTERM"""
    child = spawn_server()
    # Ready = the server answered initialize (a fixed sleep raced startup under load, so the handlers were not installed yet).
    child.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n')
    child.stdin.flush()
    assert child.stdout.readline() != b""
    child.send_signal(signal.SIGTERM)
    assert child.wait(timeout=30) == 0  # exit code 0, not killed by the signal
    child.stdin.close()
    child.stdout.close()
    child.stderr.close()
