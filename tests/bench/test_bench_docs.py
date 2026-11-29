"""S4: docs/bench.md and docs/eval/README.md document every invocation of the bench, each documented `python -m bench ...` command parses (`--help` exit 0, every flag it
uses is a flag of that command), the new hook metric is named in the docs, and the bench names no payload path literally (it locates the install through the package)."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "docs" / "bench.md", ROOT / "docs" / "eval" / "README.md"]
COMMAND = re.compile(r"^\s*uv run python -m bench(?: (?P<args>[^#\n]*))?", re.M)
INLINE = re.compile(r"`(?:uv run )?python -m bench (?P<args>[^`]*)`")


def documented() -> list[tuple[str, list[str]]]:
    found: list[tuple[str, list[str]]] = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        for m in [*COMMAND.finditer(text), *INLINE.finditer(text)]:
            words = (m.group("args") or "").replace("[", " ").replace("]", " ").split()
            if words and words[0] in ("run", "compare", "hooks", "eval"):
                found.append((words[0], [w for w in words[1:] if w.startswith("--")]))
    return found


def bench(*args):
    return subprocess.run([sys.executable, "-m", "bench", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_every_command_of_the_bench_is_documented():
    commands = {c for c, _ in documented()}
    assert commands == {"run", "compare", "hooks", "eval"}, commands


@pytest.mark.parametrize("command", ["run", "compare", "hooks", "eval"])
def test_each_documented_command_parses_help_exits_0(command):
    r = bench(command, "--help")
    assert r.returncode == 0 and r.stdout.startswith("usage: python -m bench " + command), r.stderr
    assert bench("--help").returncode == 0 and bench().returncode == 2


def test_every_flag_a_documented_command_uses_is_a_flag_of_that_command():
    for command, flags in documented():
        usage = bench(command, "--help").stdout
        for flag in flags:
            assert flag in usage or flag == "--help", f"`python -m bench {command}` documents {flag}, which its --help does not list"


def test_the_documented_commands_actually_run_where_they_are_cheap_and_offline(tmp_path):
    base = ROOT / "docs" / "bench" / "baseline-2026-11-21"
    assert bench("compare", str(base / "odd.json"), str(base / "oracle.json"), "--out", str(tmp_path / "again")).returncode == 0
    assert (tmp_path / "again" / "comparison.json").exists() and (tmp_path / "again" / "report.md").exists()
    assert bench("eval", "--dry-run").returncode == 0
    r = bench("run", "--out", str(tmp_path / "x.json"), "--repeat", "0")
    assert r.returncode == 2 and "--repeat must be an integer from 1 to 20" in r.stderr
    assert bench("run").returncode == 2 and bench("compare", "only-one.json").returncode == 2 and bench("nope").returncode == 2


def test_the_hook_startup_metric_is_named_in_the_docs_and_the_node_era_figures_are_marked_not_comparable():
    text = (ROOT / "docs" / "bench.md").read_text(encoding="utf-8")
    assert "hook_startup_ms" in text and "hook_import_ms" in text
    section = text[text.index("## Hook startup"):]
    assert "not comparable" in section.lower() and "python -X importtime" in section and "odd-claude.bench-hooks/v2" in section
    assert "meta.node" in text, "the schema-compatible runtime field is documented"


def test_the_bench_and_its_tests_never_name_a_payload_path_literally():
    banned = ["plugins" + "/odd-claude", "payl" + "oad/"]
    hits = [f"{f.relative_to(ROOT)}: {b}" for d in (ROOT / "bench" / "odd_bench", ROOT / "tests" / "bench") for f in d.rglob("*.py") for b in banned if b in f.read_text(encoding="utf-8")]
    assert hits == []
