"""Differential: install, update, conflict handling and uninstall run through v9 `dist/installer/plan.js` and through Python on twin sandboxes
leave byte-identical trees (Claude dir, odd home incl. manifest key order and profile state) and equal results. Sandboxed HOME, never the real one."""
import json
import os
import re
import stat

import pytest

from installer.kit import make_home, make_source, put
from lib.v9_oracle import DIST, needs_v9, v9
from odd_claude.installer.models import build_selection
from odd_claude.installer.plan import InstallOptions, run_install, run_uninstall

pytestmark = [needs_v9, pytest.mark.skipif(not (DIST / "installer").is_dir(), reason="v9 dist/installer missing")]

CAMEL = {"claude_dir": "claudeDir", "odd_home": "oddHome", "versions_dir": "versionsDir", "current_link": "currentLink", "data_dir": "dataDir", "manifest_path": "manifestPath", "backups_dir": "backupsDir"}
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-\d{3}Z")
HEX = re.compile(r'"[0-9a-f]{64}"')
ISO = re.compile(r'"installedAt": "[^"]+"')


def snapshot(root, mask):
    """rel -> (kind, masked content, mode) for everything under root; sandbox paths and timestamps are masked."""
    out = {}
    for d, dirs, files in os.walk(root):
        for n in [*dirs, *files]:
            p = os.path.join(d, n)
            rel = TS.sub("TS", os.path.relpath(p, root))
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("link", os.readlink(p), None)
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ("dir", None, stat.S_IMODE(st.st_mode))
            else:
                body = open(p, "rb").read().decode("utf-8", "replace").replace(mask, "<SB>")
                if rel.endswith("manifest.json"):  # hashes cover sandbox-specific resolved paths; behavior parity shows in the conflict results
                    body = HEX.sub('"H"', ISO.sub('"installedAt": "T"', body))
                out[rel] = ("file", body, stat.S_IMODE(st.st_mode))
    return out


def norm(r, mask):
    return json.loads(TS.sub("TS", json.dumps(r).replace(mask, "<SB>")))


def twin(tmp_path):
    src = make_source(tmp_path)
    put(src, "claude-md/10-core.md", "Core ${CLAUDE_PLUGIN_ROOT}\n")
    put(src, "claude-md/20-style.md", "Style\n")
    put(src, "rules/odd-a.md", "see ${CLAUDE_PLUGIN_ROOT}/support\n")
    put(src, "workflows/odd-4r-review.js", "// v1\n")
    put(src, "statusline/statusline.sh", "#!/bin/sh\n", 0o755)
    homes = []
    for side in ("v9", "py"):
        base = tmp_path / side
        base.mkdir()
        h = make_home(base)
        put(h.paths.claude_dir, "settings.json", '{"keep": true}\n')
        put(h.paths.claude_dir, "CLAUDE.md", "# Mine\n\nuser text\n")
        homes.append(h)
    return src, homes


def run_both(src, homes, version, selection):
    """Same install on both sides; returns the two normalized results."""
    res = []
    for side, h in zip(("v9", "py"), homes):
        if side == "v9":
            p = {CAMEL[k]: v for k, v in vars(h.paths).items()}
            r = v9("installer/plan", "runInstall", {"paths": p, "sourceRoot": src, "version": version, "selection": selection})
        else:
            r = run_install(InstallOptions(paths=h.paths, source_root=src, version=version, selection=selection))
            r = {"backupDir": r.backup_dir, "written": r.written, "conflicts": r.conflicts, "removed": r.removed, "version": r.version, "payloadChanged": r.payload_changed, "warnings": r.warnings}
        res.append(norm(r, os.path.dirname(h.paths.odd_home)))
    return res


def assert_twin(homes):
    a, b = (snapshot(h.home, h.home) for h in homes)
    b = {k: v for k, v in b.items() if not k.endswith("/VERSION")}  # v10 only: the staged product version the status line reads (S4)
    assert a.keys() == b.keys()
    for k in a:
        assert a[k] == b[k], k


def test_install_update_conflict_uninstall_match_v9(tmp_path):
    src, homes = twin(tmp_path)
    sel = build_selection("economy", {"odd-worker": "opus"})
    r9, rp = run_both(src, homes, "1.0.0", sel)
    assert r9 == rp
    assert_twin(homes)
    # a user edit of an owned file, a user edit of a block, a new payload version
    for h in homes:
        with open(os.path.join(h.paths.claude_dir, "rules/odd-a.md"), "a") as f:
            f.write("mine\n")
        p = os.path.join(h.paths.claude_dir, "CLAUDE.md")
        t = open(p).read()
        open(p, "w").write(t.replace("Style", "Style mine"))
    put(src, "workflows/odd-4r-review.js", "// v2\n")
    put(src, "claude-md/20-style.md", "Style v2\n")
    put(src, "rules/odd-a.md", "see v2\n")
    os.remove(os.path.join(src, "support/test-first.md"))
    r9, rp = run_both(src, homes, "1.1.0", sel)
    assert r9 == rp
    assert rp["conflicts"] and rp["backupDir"]
    assert_twin(homes)
    # idempotent third run
    r9, rp = run_both(src, homes, "1.1.0", sel)
    assert r9 == rp
    assert_twin(homes)
    for side, h in zip(("v9", "py"), homes):
        if side == "v9":
            p = {CAMEL[k]: v for k, v in vars(h.paths).items()}
            u = v9("installer/plan", "runUninstall", {"paths": p, "purge": True})
            u = {"removed": u["removed"], "kept": u["kept"]}
        else:
            r = run_uninstall(h.paths, purge=True)
            u = {"removed": r.removed, "kept": r.kept}
        assert u["kept"], "the edited file and block stay"
    assert_twin(homes)


def test_dry_run_plan_matches_v9(tmp_path):
    from odd_claude.installer.plan import install_plan, uninstall_plan

    src, homes = twin(tmp_path)
    sel = build_selection("max")
    outs = []
    for side, h in zip(("v9", "py"), homes):
        if side == "v9":
            p = {CAMEL[k]: v for k, v in vars(h.paths).items()}
            a = v9("installer/plan", "installPlan", {"paths": p, "sourceRoot": src, "version": "1.0.0", "selection": sel})
            u = v9("installer/plan", "uninstallPlan", {"paths": p, "purge": True})
            outs.append((norm({"i": a["actions"], "w": a["warnings"], "u": u["actions"]}, os.path.dirname(h.paths.odd_home))))
        else:
            a = install_plan(InstallOptions(paths=h.paths, source_root=src, version="1.0.0", selection=sel))
            outs.append(norm({"i": a.actions, "w": a.warnings, "u": uninstall_plan(h.paths, purge=True).actions}, os.path.dirname(h.paths.odd_home)))
    assert outs[0] == outs[1]
