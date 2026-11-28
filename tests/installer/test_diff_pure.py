"""Differential: the pure installer functions against the compiled v9 modules (`plugins/odd-claude/dist/installer/*.js`) on the same inputs."""
import itertools

import pytest

from installer.kit import agent_md
from lib.v9_oracle import DIST, needs_v9, v9_many
from odd_claude.installer import claude_md, manifest, models, payload, paths as P, placeholders, plan, release

pytestmark = [needs_v9, pytest.mark.skipif(not (DIST / "installer").is_dir(), reason="v9 dist/installer missing")]


def both(module, fn, calls, py):
    """Runs every call on v9 and Python; a thrown error compares by message."""
    exp = v9_many(f"installer/{module}", fn, calls)
    for args, e in zip(calls, exp):
        try:
            got = py(*args)
        except Exception as ex:  # noqa: BLE001
            got = {"__error__": str(ex)}
        assert got == e, (fn, args)


def test_locale_key_orders_like_js_locale_compare():
    words = ["skills/odd-doctor/SKILL.md", "skills/odd-doctor/refs/extra.md", "agents/odd-jd-fix.md", "agents/odd-jd-judge-a.md", "a_b", "a-b", "a.b", "a/b", "aB", "ab", "AB", "a1", "a b",
             "rules/sub/odd-b.md", "rules/odd-a.md", "output_styles", "output-styles/odd.md", "x.y", "xy", "x-y", "Zed", "zed", "é", "e", "f", "10-core", "2-x", "core", "Core", "CLAUDE.md", "claude-md/x", "2026-11-28T12-00-00-000Z", "2026-11-28T12-00-00-000Z-1"]
    import json
    import subprocess

    from odd_claude.installer.paths import locale_key

    out = subprocess.run(["node", "-e", f"console.log(JSON.stringify({json.dumps(words)}.sort((a,b)=>a.localeCompare(b))))"], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == sorted(words, key=locale_key)


ENVS = [{}, {"CLAUDE_CONFIG_DIR": "/c"}, {"ODD_CLAUDE_HOME": "/o"}, {"ODD_CLAUDE_HOME": "/o", "ODD_CLAUDE_DATA": "/d"}, {"CLAUDE_PLUGIN_DATA": "/legacy"}, {"CLAUDE_CONFIG_DIR": "", "ODD_CLAUDE_HOME": ""}, {"ODD_CLAUDE_DATA": ""}]


def test_resolve_install_paths():
    camel = {"claude_dir": "claudeDir", "odd_home": "oddHome", "versions_dir": "versionsDir", "current_link": "currentLink", "data_dir": "dataDir", "manifest_path": "manifestPath", "backups_dir": "backupsDir"}
    both("paths", "resolveInstallPaths", [[e, "/h"] for e in ENVS], lambda e, h: {camel[k]: v for k, v in vars(P.resolve_install_paths(e, h)).items()})


def test_versions_and_placeholders_and_release_names():
    vs = ["1.0.0", "v1.0.0", "1.2.0", "1.10.0", "1.0.0-rc.1", "1.0.0-rc.2", "1.0.0-rc.10", "1.0.0-alpha", "1.0.0-1", "1.0", "1", "2.0.0+build", "x", "", "1.0.0-rc", "1.0.0-rc.1.2", "01.2", "-1"]
    both("payload", "compareVersions", [list(p) for p in itertools.product(vs, vs)], payload.compare_versions)
    both("payload", "assertVersion", [[v] for v in [*vs, "../x", "a/b", ".h", "1..2", "a b", "ok_1+2"]], payload.assert_version)
    texts = ["${CLAUDE_PLUGIN_ROOT}/x ${CLAUDE_PLUGIN_DATA} ${CLAUDE_SESSION_ID}", "none", "$&", "${CLAUDE_PLUGIN_ROOT}${CLAUDE_PLUGIN_ROOT}"]
    vals = [{"root": "/r", "data": "/d"}, {"root": "$&", "data": "$1"}, {"root": "", "data": "$$"}]
    both("placeholders", "resolvePlaceholders", [[t, v] for t in texts for v in vals], placeholders.resolve_placeholders)
    both("release", "releaseTag", [["1.0.0"], ["v2"]], release.release_tag)
    both("release", "payloadAsset", [["1.0.0"], ["10.0.0-rc.1"]], release.payload_asset)
    both("release", "payloadTopDir", [["1.0.0"]], release.payload_top_dir)
    both("release", "releaseRepo", [[e] for e in [{}, {"ODD_CLAUDE_REPO": "a/b"}, {"ODD_CLAUDE_REPO": ""}]], release.release_repo)
    both("manifest", "sha256", [[s] for s in ["", "abc", "é\U0001f600", "\ud800", "a\r\nb"]], manifest.sha256)


AGENTS = [agent_md("odd-worker"), agent_md("odd-explore", "haiku"), "---\r\nname: x\r\nmodel: haiku\r\n---\r\nbody\r\n", "---\nname: x\n---", "---\nname: x\n---\n", "no frontmatter", "---\nmodel: a\nmodel: b\neffort: low\n---\nx", "---\r\nname: x\r\n---\r\nb", "---\nname: x\nmodel: opus tail: 1\n---\nb", "---\n---\nbody", "---\nxmodel: no\n---\n"]


def test_agent_frontmatter_edits():
    both("models", "applyAgentModel", [[t, m] for t in AGENTS for m in ["opus", "$&"]], models.apply_agent_model)
    both("models", "applyAgentEffort", [[t, e] for t in AGENTS for e in ["high", "$1"]], models.apply_agent_effort)


def test_selections_and_coverage():
    both("models", "defaultSelection", [[p] for p in ["balanced", "economy", "max", "custom"]], models.default_selection)
    both("models", "buildSelection", [[p, o] for p in ["balanced", "economy", "max", "custom", "nope"] for o in [{}, {"odd-worker": "opus"}, {"odd-worker": "sonnet"}, {"odd-nope": "opus"}, {"odd-worker": "gpt"}]], models.build_selection)
    sels = [models.default_selection(), models.build_selection("economy"), models.build_selection("balanced", {"odd-worker": "haiku"})]
    both("models", "roleEffort", [[s, r] for s in sels for r in ["odd-worker", "odd-explore", "odd-verify", "unknown", "review-refuter"]], models.role_effort)
    files = [[f"{r}.md" for r in models.PROFILE_ROLES], ["extra.md", "odd-worker.md", "notmd"], []]
    both("models", "roleCoverage", [[f] for f in files], models.role_coverage)


def blk(i, t, eol="\n"):
    return f"<!-- odd-claude:{i} -->{eol}{t}{eol}<!-- /odd-claude:{i} -->"


DOCS = [
    None, "", "user\n", "# Mine\r\nkeep\n\nno newline", blk("core", "A") + "\n", blk("core", "A") + "\n\n" + blk("style", "S") + "\n", "top\n\n" + blk("core", "edited") + "\n\nbottom\n",
    blk("core", "A", "\r\n") + "\r\n", f"```\n{blk('core', 'A')}\n```\n", f"~~~\n{blk('core', 'A')}\n", blk("core", "a") + "\n" + blk("core", "b") + "\n", "<!-- /odd-claude:core -->\n",
    "<!-- odd-claude:other -->\nno close\n", blk("x", "1") + "\n" + blk("style", "S"), blk("style", "S"), "<!--odd-claude:core-->\nA\n<!--  /odd-claude:core  -->\n", "x",
]
DESIRED = [[], [{"id": "core", "text": "A"}], [{"id": "core", "text": "A"}, {"id": "style", "text": "S"}], [{"id": "core", "text": "A2"}, {"id": "style", "text": "S"}]]
OWNED = [{}, {"core": manifest.sha256("A")}, {"core": manifest.sha256("old")}, {"style": manifest.sha256("S"), "core": manifest.sha256("A")}, {"x": manifest.sha256("1")}]


def test_plan_and_apply_blocks():
    calls = [[d, w, o] for d in DOCS for w in DESIRED for o in OWNED]
    exp = v9_many("installer/claude-md", "planBlocks", calls)
    for args, e in zip(calls, exp):
        assert claude_md.plan_blocks(*args) == e, args
    both("claude-md", "applyBlocks", [[d, e] for (d, _, _), e in zip(calls, exp)], claude_md.apply_blocks)


def test_summarize_plan():
    plans = [
        {"actions": [], "warnings": []},
        {"actions": [{"area": "file", "action": "create", "path": "/a"}, {"area": "file", "action": "conflict", "path": "/b", "detail": "edited"}, {"area": "file", "action": "conflict", "path": "/c"}, {"area": "payload", "action": "update", "path": "/p"}, {"area": "data", "action": "keep", "path": "/d"}], "warnings": ["w1", "w2"]},
        {"actions": [{"area": "profile", "action": "unchanged", "path": "/p"}, {"area": "manifest", "action": "create", "path": "/m"}, {"area": "file", "action": "create", "path": "/z"}]},
    ]
    both("plan", "summarizePlan", [[p] for p in plans], plan.summarize_plan)
