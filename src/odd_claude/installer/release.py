"""The GitHub Release contract for v10 (port of v9 installer/release.ts). The release scripts (Phase 8) produce exactly these names; the updater consumes them."""
from collections.abc import Mapping

RELEASE_REPO = "carsimax/odd-plugin"
CHECKSUMS_ASSET = "checksums.txt"


def release_repo(env: Mapping[str, str | None]) -> str:
    """`ODD_CLAUDE_REPO` overrides the repository (forks, tests)."""
    return env.get("ODD_CLAUDE_REPO") or RELEASE_REPO


def release_tag(version: str) -> str:
    return f"v{version}"


def wheel_asset(version: str) -> str:
    return f"odd_claude-{version}-py3-none-any.whl"


def payload_asset(version: str) -> str:
    """Tarball whose single top-level directory is `payload_top_dir(version)`."""
    return f"odd-claude-payload-{version}.tar.gz"


def payload_top_dir(version: str) -> str:
    return f"odd-claude-{version}"
