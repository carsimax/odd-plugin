"""Test helpers (port of installer.testkit.ts): a small payload tree and temp install roots under a caller-given base dir."""
import os
import tempfile
from types import SimpleNamespace

from odd_claude.installer.paths import resolve_install_paths
from odd_claude.lib.profiles import PROFILE_ROLES


def put(root: str, rel: str, content: str | bytes, mode: int | None = None) -> None:
    p = os.path.join(str(root), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
    if mode is not None:
        os.chmod(p, mode)


def read(p: str) -> str:
    """Exact text (no newline translation)."""
    with open(p, "rb") as f:
        return f.read().decode("utf-8")


def agent_md(role: str, model: str | None = None) -> str:
    m = f"model: {model}\n" if model else ""
    return f"---\nname: {role}\ndescription: test agent {role}\n{m}maxTurns: 5\n---\n\nBody of {role}.\n"


def make_source(base) -> str:
    """A minimal release payload (what stage_payload copies)."""
    root = tempfile.mkdtemp(prefix="odd-src-", dir=str(base))
    put(root, "support/verification.md", "Support: see ${CLAUDE_PLUGIN_ROOT}/support/memory.md and data ${CLAUDE_PLUGIN_DATA}\n")
    put(root, "support/memory.md", "memory doc\n")
    put(root, "support/test-first.md", "support ${CLAUDE_PLUGIN_ROOT}/x\n")
    put(root, "hooks/hooks.json", "{}\n")
    put(root, "output-styles/odd.md", "style at ${CLAUDE_PLUGIN_ROOT}/support\n")
    put(root, "skills/odd-doctor/SKILL.md", '---\nname: odd-doctor\n---\nRun `node "${CLAUDE_PLUGIN_ROOT}/dist/cli/doctor.js" --data-dir "${CLAUDE_PLUGIN_DATA}"` for ${CLAUDE_SESSION_ID}\n')
    put(root, "skills/odd-doctor/refs/extra.md", "extra\n")
    for role in PROFILE_ROLES:
        put(root, f"agents/{role}.md", agent_md(role, "haiku" if role == "odd-explore" else None))
    return root


def make_home(base) -> SimpleNamespace:
    home = tempfile.mkdtemp(prefix="odd-home-", dir=str(base))
    return SimpleNamespace(home=home, paths=resolve_install_paths({}, home))


def make_wheel(base, content: bytes = b"wheel-1") -> str:
    """A stand-in release wheel file (the fake uv never reads it); its bytes decide the recorded sha256."""
    d = tempfile.mkdtemp(prefix="odd-whl-", dir=str(base))
    put(d, "odd_claude-1.0.0-py3-none-any.whl", content)
    return os.path.join(d, "odd_claude-1.0.0-py3-none-any.whl")
