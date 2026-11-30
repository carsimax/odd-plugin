"""`odd-claude scratch-copy <dest>` (internal, used by `odd-verify`): copies the current directory to `<dest>` without `.git` and without any path the
PreToolUse guard treats as sensitive (the guard's own matcher, one source of truth). Symlinks are copied as links, never followed; sockets, FIFOs and devices are skipped and listed. The skipped paths
(relative, paths only, never contents) go to `<dest>/../skipped.txt`. Exit 0 on success, 1 on any failure, 2 on usage."""
import os
import shutil
import stat
import sys

from ..lib.guards.sensitive import is_sensitive_path
from ..lib.system import CliResult, run_main


def _skip(rel: str, name: str) -> bool:
    return name == ".git" or is_sensitive_path(rel)


def scratch_copy_cli(argv: list[str]) -> CliResult:
    if len(argv) != 1:
        return CliResult(2, stderr="usage: odd-claude scratch-copy <dest>")
    src, dest = os.path.realpath("."), os.path.realpath(argv[0])
    if dest == src or dest.startswith(src + os.sep):
        return CliResult(1, stderr=f"odd-claude scratch-copy: {argv[0]} is inside the source tree")
    if os.path.exists(dest) and not os.path.isdir(dest):
        return CliResult(1, stderr=f"odd-claude scratch-copy: {argv[0]} exists and is not a directory")
    if os.path.isdir(dest) and os.listdir(dest):
        return CliResult(1, stderr=f"odd-claude scratch-copy: {argv[0]} exists and is not empty")
    skipped: list[str] = []
    try:
        os.makedirs(dest, exist_ok=True)
        def fail(err: OSError) -> None:
            raise err

        for root, dirs, files in os.walk(src, onerror=fail):  # followlinks stays False: linked directories are handled as files below
            rel_root = os.path.relpath(root, src)
            rel = lambda n: n if rel_root == "." else f"{rel_root}/{n}"  # noqa: E731
            keep = []
            for d in dirs:
                if _skip(rel(d), d):
                    skipped.append(rel(d))
                elif os.path.islink(os.path.join(root, d)):
                    files.append(d)
                else:
                    keep.append(d)
            dirs[:] = keep
            os.makedirs(os.path.join(dest, rel_root), exist_ok=True)
            for f in files:
                mode = os.lstat(os.path.join(root, f)).st_mode
                if _skip(rel(f), f) or not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):  # sockets, FIFOs and devices cannot be copied
                    skipped.append(rel(f))
                else:
                    shutil.copy2(os.path.join(root, f), os.path.join(dest, rel_root, f), follow_symlinks=False)
        skipped_file = os.path.join(os.path.dirname(dest), "skipped.txt")
        with open(skipped_file, "w", encoding="utf-8") as fh:
            fh.write("".join(f"{p}\n" for p in sorted(skipped)))
    except OSError as err:
        return CliResult(1, stderr=f"odd-claude scratch-copy: {err}")
    return CliResult(0, f"copied to {dest}; skipped {len(skipped)} (list: {skipped_file})")


def main() -> CliResult:
    return scratch_copy_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
