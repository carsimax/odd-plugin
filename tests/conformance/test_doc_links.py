"""S7: every relative link in README.md, docs/ and payload/ markdown resolves to an existing path."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted([ROOT / "README.md", *(ROOT / "docs").rglob("*.md"), *(ROOT / "payload").rglob("*.md")])
LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)


def broken(files=FILES, root=ROOT) -> list[str]:
    out = []
    for f in files:
        text = FENCE.sub("", f.read_text(errors="replace"))
        for target in LINK.findall(text):
            if re.match(r"([a-z][a-z0-9+.-]*:|#)", target, re.I):
                continue
            if not (f.parent / target.split("#")[0]).resolve().exists():
                out.append(f"{f.relative_to(root)}: {target}")
    return out


def test_every_relative_markdown_link_resolves():
    assert broken() == []


def test_the_check_catches_a_broken_link(tmp_path):
    (tmp_path / "a.md").write_text("[ok](b.md) [bad](nope.md#x) [url](https://x.y) [anchor](#z)\n```\n[code](gone.md)\n```\n")
    (tmp_path / "b.md").write_text("")
    assert broken([tmp_path / "a.md"], tmp_path) == ["a.md: nope.md#x"]
