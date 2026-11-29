"""docs/contracts/upstream-parity.md (S8): every bullet names an upstream path, an odd path that exists, and a reason."""
import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "upstream-parity.md"
ROOT = DOC.parents[2]
BULLET = re.compile(r"^- \*\*(.+?)\*\* — upstream: `([^`]*)`; odd: `([^`]*)`; reason: (.+)$")
UPSTREAM = re.compile(r"^upstream/(gentle-shell|gentle-ai)/[^\s:]+(:\d+(-\d+)?)?$")


def bullets() -> list[re.Match[str]]:
    lines = [ln for ln in DOC.read_text().split("\n") if ln.startswith("- **")]
    parsed = [(ln, BULLET.match(ln)) for ln in lines]
    assert [ln for ln, m in parsed if not m] == [], "bullets that do not follow the register shape"
    return [m for _, m in parsed if m]


def test_register_has_the_expected_items():
    names = " ".join(m.group(1) for m in bullets())
    assert len(bullets()) >= 40
    for needle in ("plan" + "-check", "child safety", "graph-v1", "Go binary", "Engram and codegraph", "Pi-only guards"):
        assert needle.lower() in names.lower(), needle


def test_every_bullet_has_a_well_formed_upstream_path_and_a_reason():
    for m in bullets():
        assert UPSTREAM.match(m.group(2)), f"{m.group(1)}: upstream path {m.group(2)!r}"
        assert m.group(4).strip(), m.group(1)


def test_every_odd_path_exists():
    for m in bullets():
        path = m.group(3)
        assert not path.startswith("/") and ".." not in path, f"{m.group(1)}: {path}"
        assert (ROOT / path).exists(), f"{m.group(1)}: missing odd path {path}"
