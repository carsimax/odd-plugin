"""Minimal stdio MCP client: ONE fresh server process per operation (so latency includes process start), newline-delimited JSON-RPC."""
import json
import queue
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .process import Aborted

_POLL_S = 0.05


class McpProtocolError(Exception):
    """The server broke the protocol (a line that is not JSON): a failure of the product under test, not a crash of the bench."""


@dataclass
class McpResult:
    text: str  # concatenated text content of a tool result (what the agent sees); empty for tools/list
    is_error: bool
    result: Any  # raw JSON-RPC result
    ms: float  # wall-clock ms from spawn to the result


def mcp_operation(server: Sequence[str], op: dict[str, Any], *, cwd: str, env: Mapping[str, str], deadline_ms: float, cancel: threading.Event | None = None) -> McpResult:
    """`op` is `{"method": "tools/list" | "tools/call", "params"?}`; `server` the command line that serves MCP on stdio."""
    method = op["method"]
    if cancel is not None and cancel.is_set():
        raise Aborted(f"mcp {method} aborted before it started")
    t0 = time.perf_counter()
    child = subprocess.Popen(list(server), cwd=cwd, env=dict(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    lines: queue.Queue[str | None] = queue.Queue()

    def reader() -> None:
        assert child.stdout is not None
        for line in child.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def send(m: dict[str, Any]) -> None:
        assert child.stdin is not None
        try:
            child.stdin.write(json.dumps(m) + "\n")
            child.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "odd-bench", "version": "0"}}})
        while True:
            if cancel is not None and cancel.is_set():
                raise Aborted(f"mcp {method} aborted")
            if (time.perf_counter() - t0) * 1000 >= deadline_ms:
                raise TimeoutError(f"mcp {method} deadline exceeded after {deadline_ms:g}ms")
            try:
                line = lines.get(timeout=_POLL_S)
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("mcp server exited before answering")
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                raise McpProtocolError(f"mcp server wrote a non-JSON line: {line.strip()[:200]}")
            if msg.get("id") == 1:
                send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                send({"jsonrpc": "2.0", "id": 2, "method": method, **({"params": op["params"]} if "params" in op else {})})
            if msg.get("id") == 2:
                ms = (time.perf_counter() - t0) * 1000
                if msg.get("error"):
                    raise RuntimeError(f"mcp error: {msg['error'].get('message')}")
                result = msg.get("result") or {}
                text = "".join(c.get("text") or "" for c in result.get("content") or [] if c.get("type") == "text")
                return McpResult(text, result.get("isError") is True, msg.get("result"), ms)
    finally:
        child.kill()
        child.wait()
        for pipe in (child.stdin, child.stdout):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
