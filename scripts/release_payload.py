"""Builds the v10 release assets into --bundle <dir>: odd_claude-<v>-py3-none-any.whl (`uv build --wheel`), odd-claude-payload-<v>.tar.gz and checksums.txt.
Usage: uv run python scripts/release_payload.py --version <v> --bundle <dir>
The tarball has one top dir `odd-claude-<v>/` with exactly the PAYLOAD_ITEMS of plugins/odd-claude plus a VERSION file, and is byte-identical across runs.
Everything is built in a temp dir first, so a failure writes nothing under --bundle."""
import gzip
import io
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

from odd_claude.installer.manifest import sha256
from odd_claude.installer.payload import PAYLOAD_ITEMS, assert_version, build_wheel, read_tree
from odd_claude.installer.release import CHECKSUMS_ASSET, payload_asset, payload_top_dir, wheel_asset

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins" / "odd-claude"


def fail(msg: str) -> None:
    sys.stderr.write(f"release-payload: {msg}\n")
    sys.exit(1)


def opt(args: list[str], name: str) -> str | None:
    i = args.index(name) if name in args else -1
    return args[i + 1] if 0 <= i < len(args) - 1 and not args[i + 1].startswith("--") else None  # a following flag is not a value


def payload_files(version: str) -> dict[str, tuple[bytes, int]]:
    """Raw payload files (placeholders stay unresolved; staging resolves them at install time) plus VERSION, by posix path."""
    files: dict[str, tuple[bytes, int]] = {}
    for item in PAYLOAD_ITEMS:
        p = SOURCE / item
        if p.is_dir():
            files.update({f"{item}/{rel}": (f.data, f.mode) for rel, f in read_tree(str(p)).items()})
        elif p.exists():
            files[item] = (p.read_bytes(), p.stat().st_mode & 0o777)
    if not files:
        fail(f"no payload found under {SOURCE}")
    files["VERSION"] = (f"{version}\n".encode(), 0o644)
    return files


def tarball(version: str, files: dict[str, tuple[bytes, int]]) -> bytes:
    """Fixed order, owners, mtimes and modes, and a gzip header without a timestamp."""
    top = payload_top_dir(version)
    dirs = {top}
    for rel in files:
        parts = f"{top}/{rel}".split("/")
        dirs.update("/".join(parts[:i]) for i in range(2, len(parts)))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for name, data, mode in sorted([(d, None, 0o755) for d in dirs] + [(f"{top}/{r}", d, m) for r, (d, m) in files.items()]):
            ti = tarfile.TarInfo(name)
            ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = 0, 0, 0, "", ""
            if data is None:
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(ti)
            else:
                ti.size, ti.mode = len(data), 0o755 if mode & 0o111 else 0o644
                tf.addfile(ti, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(buf.getvalue())
    return out.getvalue()


def main(args: list[str]) -> None:
    version, bundle = opt(args, "--version"), opt(args, "--bundle")
    if not version:
        fail("--version <v> is required")
    try:
        assert_version(version)
    except ValueError as e:
        fail(str(e))
    if not bundle:
        fail("--bundle <path> is required")
    work = tempfile.mkdtemp(prefix="odd-release-")
    try:
        try:
            built = build_wheel(str(ROOT), os.path.join(work, "wheel"))
        except RuntimeError as e:
            fail(str(e))
        if os.path.basename(built) != wheel_asset(version):
            fail(f"the wheel is {os.path.basename(built)} but --version {version} needs {wheel_asset(version)}; bump pyproject.toml first")
        assets = {wheel_asset(version): Path(built).read_bytes(), payload_asset(version): tarball(version, payload_files(version))}
        names = sorted(assets)
        assets[CHECKSUMS_ASSET] = "".join(f"{sha256(assets[n])}  {n}\n" for n in names).encode()
        out = Path(bundle).resolve()
        out.mkdir(parents=True, exist_ok=True)
        for n, data in assets.items():
            (out / n).write_bytes(data)
        sys.stdout.write("".join(f"{out / n}\n" for n in [payload_asset(version), wheel_asset(version), CHECKSUMS_ASSET]))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1:])
