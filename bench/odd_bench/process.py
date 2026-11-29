"""Fresh-process runner with a per-process deadline and cooperative cancellation (a journey that ended kills what is still running)."""
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

_POLL_S = 0.05


class Aborted(Exception):
    """The journey ended (deadline or failure): nobody waits for this operation any more."""


@dataclass
class ProcessResult:
    code: int | None  # None when the process was killed (deadline, cancellation or a signal)
    stdout: str
    stderr: str
    timed_out: bool
    ms: float


def run_process(command: str, args: Sequence[str], *, deadline_ms: float, cwd: str | None = None, env: Mapping[str, str] | None = None, stdin: str = "", cancel: threading.Event | None = None) -> ProcessResult:
    """Runs one fresh process; kills it when the deadline passes (`timed_out`). Never raises for a non-zero exit; raises when it cannot start or `cancel` is set."""
    if cancel is not None and cancel.is_set():
        raise Aborted(f"{command} aborted before it started")
    t0 = time.perf_counter()
    proc = subprocess.Popen([command, *args], cwd=cwd, env=None if env is None else dict(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    timed_out = False
    pending: str | None = stdin
    while True:
        try:
            out, err = proc.communicate(pending, timeout=_POLL_S)
            break
        except subprocess.TimeoutExpired:
            pending = None
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.communicate()
                raise Aborted(f"{command} aborted") from None
            if (time.perf_counter() - t0) * 1000 >= deadline_ms:
                timed_out = True
                proc.kill()
                out, err = proc.communicate()
                break
    code = proc.returncode
    return ProcessResult(None if code is None or code < 0 else code, out or "", err or "", timed_out, (time.perf_counter() - t0) * 1000)
