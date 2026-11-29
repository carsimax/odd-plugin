"""S5: no node instructions in shipped payload text or in Python user-facing strings. Standalone (no shared fixtures)."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "payload"
PAYLOAD_ITEMS = ("agents", "workflows", "skills", "claude-md", "rules", "output-styles", "support", "statusline")
NODE_TEXT = re.compile(r"node [^ ]*dist/|dist/cli/|\b[a-z-]+\.js\b|\bnpm (test|run|ci|install)\b")

#: S5 (d): project-side script text, not odd runtime.
PAYLOAD_ALLOW = {"skills/tui-design/references/visual-loop.md"}
#: S5 (d): intentional v9-compatibility code (it reads/rewrites v9 installs, hooks and plugin state; lib/status.py has no hits);
#: and review/risk.py, whose literals are patterns of the reviewed repository's own file names (e.g. `jest.config.js`), not hints.
PY_ALLOW = ("installer/", "lib/system.py", "review/risk.py")
#: Exact internal argv literals of the detached-spawn shim (it maps the v9 script name to the `odd_claude.cli.<name>` module).
LITERAL_ALLOW = {("lib/session_integrations.py", "codegraph-warm.js"), ("lib/session_integrations.py", "skill-registry.js")}


#: S7: docs and README. Files allowed to keep node text, exact path (or directory prefix ending in "/") and reason.
DOC_ALLOW = {
    "docs/roadmap.md": "v1-v9 history",
    "docs/roadmap-v10-python.md": "the roadmap quotes the legacy TS/JS it retires",
    "docs/research/": "dated research notes about the Node-era implementation",
    "docs/bench/": "Node-era bench baselines and findings, kept as recorded (not comparable with the Python bench)",
    "docs/eval/hard-2026-11-25.md": "dated eval result (eval task repos are JS data graded with `node --test`)",
    "docs/eval/head-to-head-2026-11-26.md": "dated eval result",
    "docs/eval/odd-skills-2026-11-25.md": "dated eval result",
    "docs/eval/odd-skills-rerun-2026-11-26.md": "dated eval result",
    "docs/eval/pilot-2026-11-25.md": "dated eval result",
    "docs/contracts/test-mapping.md": "the table names the TS cases it ported or dropped",
}
#: docs/manual.md keeps its per-release history; only these headings are checked for node text.
MANUAL_HISTORY = re.compile(r"^## (What's new in|Upgrade notes for|What's in v|What v0\.2 shipped)")


def doc_hits(root: Path = ROOT) -> list[str]:
    hits = []
    files = [root / "README.md", *sorted((root / "docs").rglob("*.md"))]
    for f in files:
        rel = f.relative_to(root).as_posix()
        if any(rel == a or (a.endswith("/") and rel.startswith(a)) for a in DOC_ALLOW):
            continue
        history = False
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("## "):
                history = rel == "docs/manual.md" and bool(MANUAL_HISTORY.match(line))
            if not history:
                hits += [f"{rel}: {m.group(0)}" for m in NODE_TEXT.finditer(line)]
    return hits


def _docstring_nodes(tree: ast.AST) -> set[int]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant):
            out.add(id(n.body[0].value))
    return out


def payload_hits(root: Path = PLUGIN) -> list[str]:
    hits = []
    for item in PAYLOAD_ITEMS:
        for f in sorted((root / item).rglob("*")) if (root / item).is_dir() else [root / item]:
            rel = f.relative_to(root).as_posix()
            if f.is_file() and rel not in PAYLOAD_ALLOW:
                hits += [f"{rel}: {m.group(0)}" for m in NODE_TEXT.finditer(f.read_text(errors="replace"))]
    return hits


def python_hits(src: Path = ROOT / "src" / "odd_claude") -> list[str]:
    hits = []
    for f in sorted(src.rglob("*.py")):
        rel = f.relative_to(src).as_posix()
        if rel.startswith(PY_ALLOW):
            continue
        tree = ast.parse(f.read_text())
        docs = _docstring_nodes(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                hits += [f"{rel}:{n.lineno}: {m.group(0)}" for m in NODE_TEXT.finditer(n.value) if (rel, m.group(0)) not in LITERAL_ALLOW]
    return hits


def test_the_payload_text_names_no_node_command():
    assert payload_hits() == []


def test_the_python_user_facing_strings_name_no_node_command():
    assert python_hits() == []


def test_the_check_catches_an_injected_node_instruction(tmp_path):
    (tmp_path / "support").mkdir()
    (tmp_path / "support" / "x.md").write_text("Runner: `npm test`, or node /a/dist/cli/x.js\n")
    assert len(payload_hits(tmp_path)) == 3
    src = tmp_path / "pkg"
    src.mkdir()
    (src / "m.py").write_text('"""doc review-mode.js is ignored."""\nUSAGE = "usage: coordinator.js [--x]"\n')
    assert python_hits(src) == ["m.py:2: coordinator.js"]


def test_the_docs_and_readme_name_no_node_command():
    assert doc_hits() == []


def test_the_doc_check_catches_node_text_outside_history_sections(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text("Run `npm test`.\n")
    (tmp_path / "docs" / "manual.md").write_text("## What's new in 1.0\nnode dist/cli/x.js\n## Install\nrun `npm ci`\n")
    assert doc_hits(tmp_path) == ["README.md: npm test", "docs/manual.md: npm ci"]
