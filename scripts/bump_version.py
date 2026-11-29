"""Sets the odd-claude version. Source of truth: `version` under [project] in pyproject.toml.
Usage: uv run python scripts/bump_version.py <semver> [--allow-downgrade]"""
import re
import sys
import tomllib
from pathlib import Path

from odd_claude.installer.payload import compare_versions

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")
# The first `version = "..."` line after the [project] header, before the next table.
PROJECT_VERSION = re.compile(r'(^\[project\][^\n]*\n(?:(?!\[)[^\n]*\n)*?version\s*=\s*")[^"]*(")', re.M)


def fail(msg: str) -> None:
    sys.stderr.write(f"bump-version: {msg}\n")
    sys.exit(1)


def main(args: list[str]) -> None:
    allow_downgrade = "--allow-downgrade" in args
    version = next((a for a in args if not a.startswith("--")), None)
    if not version:
        fail("usage: bump_version.py <semver> [--allow-downgrade]")
    if not SEMVER.fullmatch(version):
        fail(f'invalid semver "{version}"')
    text = PYPROJECT.read_text(encoding="utf-8")
    if not PROJECT_VERSION.search(text):
        fail(f'no "version" field under [project] in {PYPROJECT}')
    current = tomllib.loads(text)["project"]["version"]
    if isinstance(current, str) and SEMVER.fullmatch(current) and compare_versions(version, current) < 0 and not allow_downgrade:
        fail(f"refusing downgrade {current} -> {version} (use --allow-downgrade)")
    PYPROJECT.write_text(PROJECT_VERSION.sub(lambda m: f"{m.group(1)}{version}{m.group(2)}", text, count=1), encoding="utf-8")
    sys.stdout.write(f"{PYPROJECT}: {version}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
