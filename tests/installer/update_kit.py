"""Test helpers for update (port of update.testkit.ts): a recording fake runner and a fixture v10 release (payload tarball, wheel, checksums.txt) built with the system tar.
The fake `uv` plays its effect (`uv venv` makes venv/bin/python), so update tests never run the real uv, gh or the network."""
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

from installer.kit import make_source, put
from odd_claude.installer.manifest import sha256
from odd_claude.installer.mcp import RunResult
from odd_claude.installer.release import CHECKSUMS_ASSET, payload_asset, payload_top_dir, wheel_asset


def ok(stdout: str = "") -> RunResult:
    return RunResult(0, stdout, "")


def fail(stderr: str = "boom", code: int = 1) -> RunResult:
    return RunResult(code, "", stderr)


def fake_runner(respond=None):
    """Records every call as `{cmd, args}`; `respond(call)` may answer, otherwise exit 0."""
    calls: list[dict] = []

    def runner(cmd, args, env=None):
        c = {"cmd": cmd, "args": list(args)}
        calls.append(c)
        return (respond(c) if respond else None) or ok()

    return runner, calls


@dataclass
class FixtureRelease:
    version: str
    dir: str
    tarball: str
    wheel: str
    checksums: str


def make_release(base, version: str, tamper: str | None = None, omit_checksum_for: str | None = None) -> FixtureRelease:
    """Assets in a temp dir under `base`. `tamper` = "wheel" or "payload" changes that file after its checksum was recorded."""
    d = tempfile.mkdtemp(prefix="odd-rel-", dir=str(base))
    stage = tempfile.mkdtemp(prefix="odd-relsrc-", dir=str(base))
    src = make_source(base)
    put(src, "support/version.md", f"release {version}\n")
    shutil.copytree(src, os.path.join(stage, payload_top_dir(version)))
    tarball, wheel = payload_asset(version), wheel_asset(version)
    subprocess.run(["tar", "-czf", os.path.join(d, tarball), "-C", stage, payload_top_dir(version)], check=True)
    put(d, wheel, f"wheel {version}\n")
    names = [tarball, wheel]
    lines = [f"{sha256(open(os.path.join(d, n), 'rb').read())}  {n}" for n in names if n != omit_checksum_for]
    put(d, CHECKSUMS_ASSET, "\n".join(lines) + "\n")
    if tamper:
        put(d, wheel if tamper == "wheel" else tarball, "tampered\n")
    return FixtureRelease(version, d, tarball, wheel, CHECKSUMS_ASSET)


def fake_uv(calls=None):
    """`uv venv` makes venv/bin/python, `uv pip install` and anything else succeed. Returns a payload `Runner` (cmd list) for building installed fixtures."""

    def run(cmd):
        if calls is not None:
            calls.append(list(cmd))
        if cmd[1] == "venv":
            os.makedirs(os.path.join(cmd[-1], "bin"))
            open(os.path.join(cmd[-1], "bin", "python"), "wb").close()

    return run


def gh_runner(rel: FixtureRelease, extra=None):
    """Fake `gh` serving a fixture release, fake `uv`; `tar` goes to the real system tar. `extra(call)` may override any call."""
    calls: list[dict] = []

    def runner(cmd, args, env=None):
        calls.append({"cmd": cmd, "args": list(args)})
        x = extra({"cmd": cmd, "args": list(args)}) if extra else None
        if x:
            return x
        if cmd == "gh" and args[:2] == ["release", "view"]:
            return ok(json.dumps({"tagName": f"v{rel.version}", "assets": [{"name": n} for n in (rel.tarball, rel.wheel, rel.checksums)]}))
        if cmd == "gh" and args[:2] == ["release", "download"]:
            dest = args[args.index("-D") + 1]
            os.makedirs(dest, exist_ok=True)
            for n in (rel.tarball, rel.wheel, rel.checksums):
                shutil.copy(os.path.join(rel.dir, n), os.path.join(dest, n))
            return ok()
        if cmd == "tar":
            r = subprocess.run(["tar", *args], capture_output=True, text=True)
            return RunResult(r.returncode, r.stdout, r.stderr)
        if cmd == "uv":
            fake_uv()(["uv", *args])
        return ok()

    return runner, calls
